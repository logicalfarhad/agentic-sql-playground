"""Phase 8: plan-and-execute - plan the whole question first, then run the steps in parallel.

    START -> plan --(Send, one per step)--> step --> synthesize -> END
                                            step /
                                            step

A compound question ("Compare revenue in 2024 and 2025, and which store did better?") is
several queries. The ReAct agent discovers that one tool call at a time; a planner writes
the steps down first:

  plan        one LLM call with structured output: 1-4 standalone sub-questions.
  step        each sub-question runs through the SQL agent (the Phase 1 graph) in its own
              isolated context, *in parallel* - LangGraph's `Send` fans out one task per step
              and the `steps` reducer collects their results.
  synthesize  one LLM call writes the final answer from the step answers only. A one-step
              plan skips it: the step's answer already is the answer.

Trade-offs worth knowing (the interview part):
  * a plan is fixed up front, so it can't use what step 1 found to shape step 2 (that would
    need a replanner after each step, or a ReAct agent). Independent steps are exactly where
    planning wins: fewer, shorter contexts and parallel execution.
  * it is a *workflow* (the developer fixed the shape: plan, fan out, combine), unlike the
    deep agent (app/agent/deep.py), which plans with a todo tool and decides as it goes.
  * a bad plan (one sub-question too many, or a step that isn't standalone) costs a whole
    agent run; the guardrails below cap and clean the plan.
  * the planner doesn't know the schema, so a step must be a question, not SQL. Telling it
    that each step is "one SQL query" made a 9B model write the query, over invented tables.
"""

import re
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.runtime import Runtime
from langgraph.store.base import BaseStore
from langgraph.types import Send
from pydantic import BaseModel, Field

from app.agent.context import AgentContext
from app.agent.graph import build_graph, tool_trace
from app.agent.graph import new_turn as sql_turn
from app.agent.reflection import NOTE, checked_reply
from app.agent.toolset import Toolset, local_toolset
from app.agent.workers import _handoff_messages

MAX_STEPS = 4

PLANNER_PROMPT = """You split a user's question into sub-questions for a data analyst. The \
analyst knows the database; you don't. So write plain-language questions, never SQL, and \
never name tables or columns.

- Most questions need no splitting: return exactly one step, the question in the user's own \
words. A ranking or top-N list, a comparison between groups, or a count is ONE step.
- Split only when the question asks for separate facts, one step per fact, at most {max_steps}.
- Each step must be understandable alone: repeat the year, the store, the metric - never \
"it" or "the previous result". For a follow-up, fill in what the conversation leaves out.
- Keep the user's business terms ("active customers", "revenue") exactly as written.

Examples:
"Name the four staff members with the most rentals"
-> ["Name the four staff members with the most rentals"]  (one ranked list, not four steps)
"Which city has the most customers, and which employee handled the most rentals?"
-> ["Which city has the most customers?", "Which employee handled the most rentals?"]"""

SQL_FEEDBACK = """Those steps are SQL. Write each step as a plain-language question instead, \
without table or column names."""

SYNTHESIZE_PROMPT = """Answer the user's question from the findings below. Each finding was \
computed with SQL. Use only numbers that appear in the findings - never compute new ones. \
2-5 sentences, no SQL. Reply in English."""


class Plan(BaseModel):
    """Sub-questions that together answer the user's question."""

    steps: list[str] = Field(description="1-4 standalone questions in plain language, never SQL")


def collect_steps(old: list[dict] | None, new: list[dict] | None) -> list[dict]:
    """Reducer: parallel steps append their results; None (a new turn) clears them."""
    return [] if new is None else [*(old or []), *new]


class PlannerState(MessagesState):
    # Per-turn fields (reset by new_turn).
    question: str
    plan: list[str]
    steps: Annotated[list[dict], collect_steps]
    sql: str | None
    rows: list[dict] | None
    truncated: bool  # the row cap cut `rows`
    trace: list[dict]
    answer: str | None


class StepInput(TypedDict):
    """What one parallel step gets: its own sub-question, nothing else."""

    index: int
    step: str


# A step that is a query, not a question. The planner doesn't know the schema, so its SQL uses
# invented tables ("movies", "orders") and sends the SQL agent down the wrong path.
_SQL_STEP = re.compile(
    r"^\W*(?:sql\s+)?(select\b.+\bfrom\b|with\b.+\bas\s*\(|insert\s+into\b|delete\s+from\b|update\b.+\bset\b)",
    re.IGNORECASE | re.DOTALL,
)


def is_sql(step: str) -> bool:
    return bool(_SQL_STEP.match(step))


def clean_plan(steps: list[str], question: str) -> list[str]:
    """Guardrails on the LLM's plan: no blanks, no duplicates, at most MAX_STEPS."""
    seen, out = set(), []
    for s in steps:
        s = s.strip()
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out[:MAX_STEPS] or [question]


async def plan(state: PlannerState, runtime: Runtime[AgentContext]) -> dict:
    question = state["question"]
    history = _handoff_messages(state["messages"], question)
    planner = runtime.context.model.with_structured_output(Plan)
    messages = [SystemMessage(PLANNER_PROMPT.format(max_steps=MAX_STEPS)), *history]
    for _ in range(2):  # the plan, and one retry if it came back as SQL
        try:
            out = await planner.ainvoke(messages)
        except Exception:  # noqa: BLE001 - no plan = the question is the plan
            break
        steps = clean_plan(out.steps if out else [], question)
        if len(steps) == 1 and len(history) == 1:
            # Nothing to split and no conversation to resolve: a rewrite could only lose
            # something (a business term, the small talk), so the user's own words go on.
            break
        if not any(is_sql(s) for s in steps):
            return {"plan": steps}
        messages.append(HumanMessage(SQL_FEEDBACK))
    return {"plan": [question]}


def fan_out(state: PlannerState) -> list[Send]:
    """One `step` task per sub-question; LangGraph runs them in parallel."""
    return [Send("step", {"index": i, "step": q}) for i, q in enumerate(state["plan"])]


def make_step(sql_graph):
    async def step(state: StepInput, runtime: Runtime[AgentContext]) -> dict:
        result = await sql_graph.ainvoke(
            sql_turn(state["step"]),  # isolated: only the standalone question
            context=runtime.context,
        )
        return {
            "steps": [
                {
                    "index": state["index"],
                    "question": state["step"],
                    "answer": result["messages"][-1].text,
                    "sql": result.get("sql"),
                    "rows": result.get("rows"),
                    "truncated": result.get("truncated", False),
                    "trace": tool_trace(result["messages"]),
                }
            ]
        }

    return step


async def synthesize(state: PlannerState, runtime: Runtime[AgentContext]) -> dict:
    steps = sorted(state["steps"], key=lambda s: s["index"])
    with_rows = [s for s in steps if s["rows"]]
    last = with_rows[-1] if with_rows else steps[-1]
    reviews = []
    if len(steps) == 1:
        answer = steps[0]["answer"]
    else:
        ctx = runtime.context
        findings = "\n".join(
            f"{i + 1}. {s['question']}\n   {s['answer']}" for i, s in enumerate(steps)
        )
        messages = [
            SystemMessage(SYNTHESIZE_PROMPT),
            HumanMessage(f"Question: {state['question']}\n\nFindings:\n{findings}"),
        ]
        # A step's answer was checked when it was written, so its numbers may be quoted -
        # unless it carries a note that they are wrong.
        read = [t for s in steps for t in (s["question"], s["answer"]) if NOTE not in t]
        results = [s["rows"] for s in with_rows]
        answer, reviews = await checked_reply(
            ctx.model, messages, results, state["question"], *read
        )
    return {
        "messages": [AIMessage(answer, name="planner", additional_kwargs={"sql": last["sql"]})],
        "answer": answer,
        # The UI shows one table: the last step that produced rows. Every step's SQL is in
        # the plan, so nothing is hidden.
        "sql": last["sql"],
        "rows": last["rows"],
        "truncated": last.get("truncated", False),
        "trace": [*(t for s in steps for t in s["trace"]), *reviews],
    }


def build_planner(
    checkpointer: BaseCheckpointSaver | None = None,
    store: BaseStore | None = None,
    toolset: Toolset | None = None,
):
    toolset = toolset or local_toolset()
    builder = StateGraph(PlannerState, context_schema=AgentContext)
    builder.add_node("plan", plan)
    builder.add_node("step", make_step(build_graph(toolset=toolset)), input_schema=StepInput)
    builder.add_node("synthesize", synthesize)
    builder.add_edge(START, "plan")
    builder.add_conditional_edges("plan", fan_out, ["step"])
    builder.add_edge("step", "synthesize")  # waits for every parallel step
    builder.add_edge("synthesize", END)
    return builder.compile(checkpointer=checkpointer, store=store)


def new_turn(question: str) -> dict:
    return {
        "messages": [HumanMessage(question)],
        "question": question,
        "plan": [],
        "steps": None,
        "sql": None,
        "rows": None,
        "truncated": False,
        "trace": [],
        "answer": None,
    }


def plan_view(values: dict) -> list[dict]:
    """The plan for the API: each step with its outcome."""
    by_index = {s["index"]: s for s in values.get("steps") or []}
    return [
        {
            "step": q,
            "status": "completed" if i in by_index else "pending",
            "sql": by_index.get(i, {}).get("sql"),
            "answer": by_index.get(i, {}).get("answer"),
        }
        for i, q in enumerate(values.get("plan") or [])
    ]
