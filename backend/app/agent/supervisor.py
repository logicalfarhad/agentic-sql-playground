"""Phase 3: a supervisor that delegates to specialist sub-agents.

    START -> supervisor --(route)--> sql_agent | analyst | viz | profiler --> supervisor
                     \\--(FINISH)--> END

The supervisor is an LLM router with structured output: it reads the question and a short
status of what has been done this turn, and names the next worker (or FINISH). Workers
report back to the supervisor, never to each other - that is what distinguishes the
*supervisor* pattern from a *swarm*, where agents hand off directly (see README).

Harness guardrails around the LLM's decision, in code:
  * a worker needing data (analyst, viz) can't run before there are rows,
  * no worker runs twice in one turn (prevents ping-pong loops),
  * a routing budget per turn, and a rule-based fallback if structured output fails.

Phase 8 - rules first, LLM for the rest (routing). Most routing decisions are obvious from
the words of the question: almost everything starts with sql_agent, "plot ..." needs viz,
"why ... / what stands out" needs the analyst. `rule_route` makes those decisions in code
(free, instant, deterministic) and only the ambiguous ones go to the LLM router. That saves
at least one model call per turn and fixes a real eval failure: the LLM sent "what stands
out?" to viz instead of the analyst.
"""

import re
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.runtime import Runtime
from langgraph.store.base import BaseStore
from langgraph.types import Command
from pydantic import BaseModel, Field

from app.agent.context import AgentContext
from app.agent.graph import build_graph
from app.agent.toolset import Toolset, local_toolset
from app.agent.workers import analyst, make_profiler, make_sql_agent, viz

WORKERS = ("sql_agent", "analyst", "viz", "profiler")
NEEDS_ROWS = {"analyst", "viz"}
MAX_ROUTES_PER_TURN = 5

SUPERVISOR_PROMPT = """You coordinate a team of data specialists for a DVD-rental company. \
Decide who acts next for the user's latest question, or FINISH.

Team:
- sql_agent: answers questions from the database (counts, rankings, trends, lookups) and \
handles small talk. Almost every question starts here.
- analyst: explains a result that already exists - trends, outliers, comparisons, "why", \
"what does this mean", recommendations. Only after sql_agent returned rows.
- viz: picks the best chart for an existing result. Use it when the result has 2 or more \
rows and a numeric column (rankings, time series, breakdowns).
- profiler: data-quality checks of whole tables (missing values, distinct counts, odd \
values). Only when the user asks to profile/check data quality - it is expensive.

Examples: "Plot revenue per month" -> sql_agent, then viz. "Which categories earn most, and \
what stands out?" -> sql_agent, then analyst (explaining is the analyst's job, not viz's). \
"How many films are rated G?" -> sql_agent, then FINISH.

Rules: never call the same specialist twice in one turn. FINISH as soon as the question is \
answered; don't add specialists the question doesn't need."""

# Words that make a specialist's job explicit (English and German). Deliberately narrow: a
# rule that fires wrongly is worse than asking the LLM.
INTENTS = {
    "viz": re.compile(
        r"\b(chart|plot|graph|visuali[sz]e|visuali[sz]ation|diagram|diagramm|grafik|zeichne)",
        re.IGNORECASE,
    ),
    "analyst": re.compile(
        r"\b(why|explain|stands? out|insights?|interpret|takeaways?|recommend|what does .+ mean"
        r"|warum|erkl[äa]r|auff[äa]llig|bedeutet|empfehl)",
        re.IGNORECASE,
    ),
    "profiler": re.compile(
        r"\b(profile|profiling|data[- ]quality|datenqualit[äa]t)", re.IGNORECASE
    ),
}


def intents(question: str) -> set[str]:
    """Specialists the question explicitly asks for."""
    return {worker for worker, pattern in INTENTS.items() if pattern.search(question)}


def rule_route(state: "SupervisorState") -> str | None:
    """The next worker when the words of the question decide it; None = ask the LLM."""
    done = state.get("route") or []
    wanted = intents(state["question"])
    if not done:
        return "profiler" if "profiler" in wanted else "sql_agent"
    if state.get("rows"):
        for worker in ("viz", "analyst"):
            if worker in wanted and worker not in done:
                return worker
    return None


class Route(BaseModel):
    """The next step."""

    next: Literal["sql_agent", "analyst", "viz", "profiler", "FINISH"]
    reason: str = Field(description="One short sentence why")


class SupervisorState(MessagesState):
    # Per-turn fields (reset by new_turn).
    question: str
    route: list[str]  # workers called this turn, in order
    sql: str | None
    rows: list[dict] | None
    trace: list[dict]
    examples: list[dict]
    answer: str | None
    analysis: str | None
    chart: dict | None


def _status(state: SupervisorState) -> str:
    rows = state.get("rows")
    done = state.get("route") or []
    return "\n".join(
        [
            f"Latest question: {state['question']}",
            f"Specialists already called this turn: {', '.join(done) or 'none'}",
            (
                f"Current result: {len(rows)} rows, columns {list(rows[0])}"
                if rows
                else "Current result: no rows yet"
            ),
            f"Answer so far: {state.get('answer') or '(none)'}",
        ]
    )


def _fallback(state: SupervisorState) -> str:
    """Rule-based route when the LLM can't produce a valid decision."""
    done = state.get("route") or []
    return "sql_agent" if not done else "FINISH"


def _bare_choice(text: str) -> str | None:
    word = text.strip().strip("`\"'.").strip()
    if word.upper() == "FINISH":
        return "FINISH"
    return word if word in WORKERS else None


def enforce_rules(choice: str, state: SupervisorState) -> str:
    """Guardrails on the LLM's routing decision."""
    done = state.get("route") or []
    if len(done) >= MAX_ROUTES_PER_TURN or choice not in WORKERS:
        return "FINISH"
    if choice in done:
        return "FINISH"  # no ping-pong
    if choice in NEEDS_ROWS and not state.get("rows"):
        return "sql_agent" if "sql_agent" not in done else "FINISH"
    return choice


async def _llm_route(state: SupervisorState, model) -> str:
    try:
        router = model.with_structured_output(Route, include_raw=True)
        out = await router.ainvoke([SystemMessage(SUPERVISOR_PROMPT), HumanMessage(_status(state))])
        # Small models sometimes answer just "viz" instead of JSON: use the name if it is one.
        choice = out["parsed"].next if out["parsed"] else _bare_choice(out["raw"].text)
    except Exception:  # noqa: BLE001 - e.g. the model call itself failed
        choice = None
    return choice or _fallback(state)


async def supervisor(
    state: SupervisorState, runtime: Runtime[AgentContext]
) -> Command[Literal["sql_agent", "analyst", "viz", "profiler", "__end__"]]:
    choice = rule_route(state) or await _llm_route(state, runtime.context.model)
    choice = enforce_rules(choice, state)
    if choice == "FINISH":
        return Command(goto=END)
    # Command = state update + where to go next, decided at runtime (no static edges needed).
    return Command(goto=choice, update={"route": [*(state.get("route") or []), choice]})


def build_supervisor(
    checkpointer: BaseCheckpointSaver | None = None,
    store: BaseStore | None = None,
    toolset: Toolset | None = None,
):
    toolset = toolset or local_toolset()
    builder = StateGraph(SupervisorState, context_schema=AgentContext)
    builder.add_node("supervisor", supervisor)
    builder.add_node("sql_agent", make_sql_agent(build_graph(toolset=toolset)))
    builder.add_node("analyst", analyst)
    builder.add_node("viz", viz)
    builder.add_node("profiler", make_profiler(toolset.tools["list_tables"]))
    builder.add_edge(START, "supervisor")
    for worker in WORKERS:
        builder.add_edge(worker, "supervisor")  # workers always report back
    return builder.compile(checkpointer=checkpointer, store=store)


def new_turn(question: str) -> dict:
    """Input for one user turn: append the question, reset per-turn fields."""
    return {
        "messages": [HumanMessage(question)],
        "question": question,
        "route": [],
        "sql": None,
        "rows": None,
        "trace": [],
        "examples": [],
        "answer": None,
        "analysis": None,
        "chart": None,
    }
