r"""The Phase 1 SQL agent: a hand-built ReAct loop in LangGraph.

    START -> recall -> agent --(tool calls)--------> tools -> record_results -> agent -> ...
                             |--(SQL in text, never run)--> nudge -> agent
                             \--(final answer)------------> END

We build the graph explicitly instead of using `create_agent(...)` so every moving part is
visible: state, nodes, conditional edges, the step budget and how tool artifacts flow into
state. (`langchain.agents.create_agent` builds essentially this loop for you.)

Concepts shown here:
  * State with a reducer: `messages` uses `add_messages` (append), other keys overwrite.
  * Runtime context: per-request, read-only dependencies (the chat model, the user's
    language) are passed via `context=` instead of globals - this is also how tests inject
    a fake model.
  * Memory (Phase 2): compiled with a checkpointer, the graph keeps each thread's state
    between requests (short-term memory). `recall` reads the long-term store: similar
    past question->SQL pairs (few-shot examples) and facts about the user. Old turns are
    trimmed before each LLM call so long threads still fit the context window.
  * Output check: weaker models often *write* SQL in their answer instead of calling
    `run_sql`. The router catches that and sends the model back with a correction - a tiny
    example of the "validate the output, then retry" harness pattern.
  * Step budget: a hard cap on LLM calls so a confused model can't loop forever; when it
    is hit the agent must answer with what it has. `recursion_limit` is the backstop.
"""

import re
from typing import Literal

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.messages.utils import count_tokens_approximately, trim_messages
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.runtime import Runtime
from langgraph.store.base import BaseStore

from app.agent.context import AgentContext
from app.agent.memory import EXAMPLES_NS, facts_ns, user_examples_ns
from app.agent.toolset import Toolset, local_toolset
from app.config import get_settings

SYSTEM_PROMPT = """You are a careful data analyst for a DVD-rental company. You answer questions \
by querying its PostgreSQL database (the Pagila dataset) with the tools you have.

How to work:
1. If the question is small talk or not about the data, just answer briefly - no tools.
2. Call `list_tables` to see what exists.
3. If the question uses a business term (revenue, active customers, rentals, ...), call
   `lookup_glossary` and follow the official definition.
4. If the question names a specific place, genre, language, film or actor, call
   `find_values` to get its exact spelling before filtering on it.
5. Call `describe_table` for every table you will use, to get exact column names, value
   formats and join paths. Never guess column names.
6. Call `run_sql` with ONE PostgreSQL SELECT. Prefer readable column aliases, ORDER BY for
   rankings, and LIMIT for "top N" questions.
7. If `run_sql` returns an ERROR, read it, fix the query and retry. If the result is empty
   or looks wrong (e.g. case mismatch in a filter), investigate and retry.
8. Finish with a short answer (2-5 sentences) stating the key numbers. Do not paste the
   whole table - the user already sees the full result next to your answer. Do not include
   the SQL in your answer.

If the question is ambiguous in a way that changes the result (e.g. "best customers": by \
revenue or by number of rentals?) and there is no sensible default, call `ask_user` with 2-4 \
options before querying. Don't ask about things you can look up or reasonably assume.
If the user rejects a query, don't run it again unchanged.

Follow-up questions ("and per store?", "only 2025") refer to the conversation so far - reuse
and adapt your previous query. If the user states a lasting preference or asks you to
remember something, call `remember`.
{memory}
Reply in {language}."""

LANGUAGES = {"en": "English", "de": "German"}
HARNESS = "harness"


class AgentState(MessagesState):
    # Per-turn fields: the API resets them at the start of every turn.
    question: str
    sql: str | None
    rows: list[dict] | None
    llm_calls: int
    # Filled by `recall` from long-term memory.
    examples: list[dict]
    user_facts: list[str]


async def recall(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
    """Load relevant long-term memories for this turn."""
    store = runtime.store
    if store is None:
        return {"examples": [], "user_facts": []}
    settings = get_settings()
    user_id = runtime.context.user_id
    # Shared, curated examples plus the ones this user verified with a thumbs-up. With a
    # vector index this is a semantic search; without one it returns recent items.
    hits = []
    for namespace in (EXAMPLES_NS, user_examples_ns(user_id)):
        hits += await store.asearch(
            namespace, query=state["question"], limit=settings.few_shot_examples
        )
    # score is None when the store has no vector index (then results are just recent items).
    hits = [h for h in hits if h.score is None or h.score >= settings.min_example_score]
    hits.sort(key=lambda h: h.score if h.score is not None else 0.0, reverse=True)
    facts = await store.asearch(facts_ns(user_id), limit=20)
    return {
        "examples": [
            {"question": h.value["question"], "sql": h.value["sql"]}
            for h in hits[: settings.few_shot_examples]
        ],
        "user_facts": [f.value["text"] for f in facts],
    }


def _memory_block(state: AgentState) -> str:
    parts = []
    if state.get("user_facts"):
        facts = "\n".join(f"- {f}" for f in state["user_facts"])
        parts.append(f"\nWhat you know about this user (from earlier conversations):\n{facts}\n")
    if state.get("examples"):
        shots = "\n\n".join(f"Q: {e['question']}\nSQL:\n{e['sql']}" for e in state["examples"])
        parts.append(
            "\nVerified examples of similar questions (adapt them; still check the schema "
            f"if unsure):\n{shots}\n"
        )
    return "".join(parts)


def turn_start(messages: list) -> int:
    """Index of the current turn's user question (the last HumanMessage the harness didn't add)."""
    for i in range(len(messages) - 1, -1, -1):
        if messages[i].type == "human" and messages[i].name != HARNESS:
            return i
    return 0


def tool_trace(messages: list) -> list[dict]:
    """The current turn's tool calls: which tool, with which arguments, and whether it failed."""
    messages = messages[turn_start(messages) :]
    calls = {c["id"]: c for m in messages if isinstance(m, AIMessage) for c in m.tool_calls}
    return [
        {
            "tool": m.name,
            "args": calls.get(m.tool_call_id, {}).get("args", {}),
            # Our tools return "ERROR ..."; LangChain marks invalid calls with status="error".
            "ok": m.status != "error" and not str(m.content).lower().startswith("error"),
        }
        for m in messages
        if isinstance(m, ToolMessage)
    ]


def _history(state: AgentState) -> list:
    """Short-term memory management: the current turn always stays, earlier turns are trimmed.

    Only *earlier* turns are trimmed: if the current turn alone is over budget, trimming it
    would drop the user's question and the model would answer from the system prompt alone.
    """
    messages = state["messages"]
    start = turn_start(messages)
    earlier, current = messages[:start], messages[start:]
    budget = get_settings().max_history_tokens - count_tokens_approximately(current)
    if budget <= 0 or not earlier:
        return current
    kept = trim_messages(
        earlier,
        max_tokens=budget,
        token_counter=count_tokens_approximately,
        strategy="last",
        start_on="human",  # never start with an orphaned tool result
        allow_partial=False,
    )
    return [*kept, *current]


async def agent_step(
    state: AgentState, runtime: Runtime[AgentContext], tools: list[BaseTool]
) -> dict:
    """Ask the LLM what to do next: call tools, or answer."""
    ctx = runtime.context
    llm_calls = state.get("llm_calls", 0)
    budget = get_settings().max_agent_steps
    language = LANGUAGES.get(ctx.locale.split("-")[0], "English")
    system = SYSTEM_PROMPT.format(language=language, memory=_memory_block(state))
    messages = [SystemMessage(system), *_history(state)]

    over_budget = llm_calls >= budget - 1
    if over_budget:
        messages.append(
            HumanMessage(
                "You have reached your tool-call budget. Do not call any more tools; "
                "answer now with what you have found so far."
            )
        )

    response = await ctx.model.bind_tools(tools).ainvoke(messages)

    if over_budget and response.tool_calls:
        # The model ignored the instruction - drop the tool calls so the loop ends.
        response = AIMessage(
            content=response.text or "I could not finish the analysis within my step budget."
        )
    return {"messages": [response], "llm_calls": llm_calls + 1}


def record_results(state: AgentState) -> dict:
    """Copy the latest successful run_sql result (the tool's artifact) into state."""
    update: dict = {}
    for msg in reversed(state["messages"]):
        if not isinstance(msg, ToolMessage):
            break  # only look at the tool messages from the step that just ran
        if msg.name == "run_sql" and msg.artifact:
            update = {"sql": msg.artifact["sql"], "rows": msg.artifact["rows"]}
            break
    return update


_SQL_IN_TEXT = re.compile(r"```sql|^\s*(SELECT|WITH)\s", re.IGNORECASE | re.MULTILINE)


def route_after_agent(state: AgentState) -> Literal["tools", "nudge", "__end__"]:
    last = state["messages"][-1]
    if isinstance(last, AIMessage) and last.tool_calls:
        return "tools"
    within_budget = state.get("llm_calls", 0) < get_settings().max_agent_steps - 1
    if not state.get("rows") and within_budget and _SQL_IN_TEXT.search(last.text or ""):
        return "nudge"
    return END


def nudge(_: AgentState) -> dict:
    return {
        "messages": [
            HumanMessage(
                "You wrote SQL but did not execute it. Call the run_sql tool with the query, "
                "then answer from its result.",
                name=HARNESS,  # marks messages the harness injected, not the user
            )
        ]
    }


def build_graph(
    checkpointer: BaseCheckpointSaver | None = None,
    store: BaseStore | None = None,
    toolset: Toolset | None = None,
):
    # Phase 5: the tools are local functions or proxies to the MCP server - same graph.
    tools = (toolset or local_toolset()).sql_agent_tools()

    async def agent(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
        return await agent_step(state, runtime, tools)

    builder = StateGraph(AgentState, context_schema=AgentContext)
    builder.add_node("recall", recall)
    builder.add_node("agent", agent)
    builder.add_node("tools", ToolNode(tools))
    builder.add_node("record_results", record_results)
    builder.add_node("nudge", nudge)

    builder.add_edge(START, "recall")
    builder.add_edge("recall", "agent")
    # Like the prebuilt `tools_condition`, plus the unexecuted-SQL check.
    builder.add_conditional_edges("agent", route_after_agent)
    builder.add_edge("nudge", "agent")
    builder.add_edge("tools", "record_results")
    builder.add_edge("record_results", "agent")
    return builder.compile(checkpointer=checkpointer, store=store)


def new_turn(question: str) -> dict:
    """Graph input for one user turn: append the question, reset the per-turn fields."""
    return {
        "messages": [HumanMessage(question)],
        "question": question,
        "sql": None,
        "rows": None,
        "llm_calls": 0,
    }


# Stateless graph for scripts and tests; the API compiles one with Postgres memory.
graph = build_graph()
