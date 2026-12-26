r"""The Phase 1 SQL agent: a hand-built ReAct loop in LangGraph.

    START -> recall --(cache hit)--> cached_sql -> tools -> record_results -> agent -> END
               \-> retrieve_schema --(a defined metric in the question)--> glossary -> tools -> ...
                             \-> agent --(tool calls)--------> tools -> record_results -> agent -> ...
                             |--(SQL in text, never run)--> nudge -> agent
                             |--(answer after a query)----> reflect --(problem)--> agent
                             |                                      \--(ok)------> END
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
  * Schema retrieval (Phase 7): for a large database the harness - not the model - searches
    the schema for the question's likely tables before the first LLM call. Deterministic
    retrieval is more reliable than hoping a small model calls the search tool itself.
  * Reflection (Phase 8): before an answer based on a query leaves the graph, `reflect`
    reviews it (deterministic checks, optionally an LLM critic) and sends problems back to
    the agent once. Numbers that are still wrong after that go out with a note. With
    `escalation_model` set, the retry runs on a stronger model: a small model answers most
    questions, the big one only the ones that failed review.
  * Glossary first (Phase 8): if the question names a defined metric, `glossary` looks it up
    before the model starts, instead of hoping the model does.
  * Semantic SQL cache (Phase 8): a question that means the same as a verified example
    (same literals, high similarity) skips the tool loop - `cached_sql` runs the stored
    query through the normal tools (approval gate included) and the model only answers.
  * Step budget: a hard cap on LLM calls so a confused model can't loop forever; when it
    is hit the agent must answer with what it has. `recursion_limit` is the backstop.
"""

import re
from typing import Literal

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.messages.utils import count_tokens_approximately, trim_messages
from langchain_core.tools import BaseTool
from langgraph.cache.memory import InMemoryCache
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.runtime import Runtime
from langgraph.store.base import BaseStore
from langgraph.types import CachePolicy, Command

from app.agent.cache import cache_hit
from app.agent.context import AgentContext
from app.agent.llm import get_chat_model, resolve_model_id
from app.agent.memory import EXAMPLES_NS, facts_ns, user_examples_ns
from app.agent.reflection import check, critique, with_note
from app.agent.semantic import load_semantic_layer, metrics_in
from app.agent.sql_guard import same_but_limit
from app.agent.toolset import Toolset, local_toolset
from app.config import get_settings
from app.tracing import traced_tool_call

SYSTEM_PROMPT = """You are a careful data analyst. You answer questions by querying a \
PostgreSQL database ({dataset}) with the tools you have.
{description}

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
{schema}{memory}
Reply in English."""

HARNESS = "harness"


class AgentState(MessagesState):
    # Per-turn fields: the API resets them at the start of every turn.
    question: str
    sql: str | None
    rows: list[dict] | None
    truncated: bool  # the row cap cut `rows`
    llm_calls: int
    # Filled by `recall` from long-term memory.
    examples: list[dict]
    user_facts: list[str]
    # Filled by `retrieve_schema` for large databases (Phase 7).
    schema_hint: str
    # Reflection (Phase 8): reviews done this turn, and whether we moved to the big model.
    reflections: int
    escalated: bool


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
            namespace, query=question_of(state), limit=settings.few_shot_examples
        )
    # score is None when the store has no vector index (then results are just recent items).
    hits = [h for h in hits if h.score is None or h.score >= settings.min_example_score]
    hits.sort(key=lambda h: h.score if h.score is not None else 0.0, reverse=True)
    facts = await store.asearch(facts_ns(user_id), limit=20)
    return {
        "examples": [
            {"question": h.value["question"], "sql": h.value["sql"], "score": h.score}
            for h in hits[: settings.few_shot_examples]
        ],
        "user_facts": [f.value["text"] for f in facts],
    }


_TABLE_COUNT = re.compile(r"of (\d+) tables")


def question_of(state: AgentState) -> str:
    """This turn's question (callers that build the input by hand may only send messages)."""
    return state.get("question") or state["messages"][turn_start(state["messages"])].text


def route_after_recall(state: AgentState) -> Literal["cached_sql", "retrieve_schema"]:
    hit = cache_hit(question_of(state), state.get("examples") or [])
    return "cached_sql" if hit else "retrieve_schema"


def cached_sql(state: AgentState) -> dict:
    """Run a verified example's SQL without asking the model: a tool call made by the harness.

    It goes through the same ToolNode as the model's calls, so the approval gate, row limit
    and result recording all still apply.
    """
    hit = cache_hit(question_of(state), state["examples"])
    call = {"name": "run_sql", "args": {"sql": hit["sql"]}, "id": "cache-1", "type": "tool_call"}
    return {
        "messages": [
            AIMessage(
                "",
                tool_calls=[call],
                name=HARNESS,
                additional_kwargs={
                    "cache_hit": {"question": hit["question"], "score": round(hit["score"], 3)}
                },
            )
        ]
    }


def route_after_schema(state: AgentState) -> Literal["glossary", "agent"]:
    return "glossary" if metrics_in(question_of(state)) else "agent"


def glossary(state: AgentState) -> dict:
    """Look up the business terms in the question before the model starts.

    The prompt asks the model to do this, but a small model sometimes skips it and guesses
    ("revenue per store" by the customer's home store). Finding a defined word in a question
    needs no LLM, so the harness makes the call: a normal tool step, visible in the trace.
    """
    calls = [
        {"name": "lookup_glossary", "args": {"term": t}, "id": f"glossary-{i}", "type": "tool_call"}
        for i, t in enumerate(metrics_in(question_of(state)))
    ]
    return {"messages": [AIMessage("", tool_calls=calls, name=HARNESS)]}


def make_retrieve_schema(search: BaseTool):
    """Node: put the question's most relevant tables into the prompt (large schemas only).

    `search` is the toolset's `search_tables` - in-process or over MCP, the node doesn't care.
    """

    small_schema = False  # learnt from the first search; saves a round trip per turn

    async def retrieve_schema(state: AgentState) -> dict:
        nonlocal small_schema
        settings = get_settings()
        if settings.schema_retrieval == "off" or small_schema:
            return {"schema_hint": ""}
        try:
            hint = str(await search.ainvoke({"query": question_of(state)}))
        except Exception:  # noqa: BLE001 - retrieval is an optimisation; never fail the turn
            return {"schema_hint": ""}
        found = _TABLE_COUNT.search(hint)
        if found and int(found.group(1)) < settings.schema_retrieval_min_tables:
            small_schema = True  # list_tables is cheap and complete
        if not found or small_schema:
            return {"schema_hint": ""}
        return {"schema_hint": hint}

    return retrieve_schema


def _schema_block(state: AgentState) -> str:
    hint = state.get("schema_hint")
    if not hint:
        return ""
    return (
        "\nSchema search found these tables for the current question (start with them; use "
        f"search_tables or list_tables if something is missing):\n{hint}\n"
    )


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
    trace = []
    for m in messages:
        if isinstance(m, ToolMessage):
            trace.append(
                {
                    "tool": m.name,
                    "args": calls.get(m.tool_call_id, {}).get("args", {}),
                    # Our tools return "ERROR ..."; LangChain marks invalid calls status="error".
                    "ok": m.status != "error" and not str(m.content).lower().startswith("error"),
                }
            )
        elif m.type == "ai" and (hit := m.additional_kwargs.get("cache_hit")):
            trace.append({"tool": "sql_cache", "args": hit, "ok": True})
        elif m.type == "human" and (review := m.additional_kwargs.get("reflection")):
            # A review that sent the agent back: shown in "How I got this" like a step.
            trace.append({"tool": f"reflect:{review['check']}", "args": review, "ok": True})
    return trace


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
    dataset = load_semantic_layer()["dataset"]
    system = SYSTEM_PROMPT.format(
        dataset=dataset["name"],
        description=dataset["description"].strip(),
        schema=_schema_block(state),
        memory=_memory_block(state),
    )
    messages = [SystemMessage(system), *_history(state)]

    over_budget = llm_calls >= budget - 1
    if over_budget:
        messages.append(
            HumanMessage(
                "You have reached your tool-call budget. Do not call any more tools; "
                "answer now with what you have found so far."
            )
        )

    model = escalation_model() if state.get("escalated") else ctx.model
    response = await (model or ctx.model).bind_tools(tools).ainvoke(messages)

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
            update = {k: msg.artifact[k] for k in ("sql", "rows", "truncated")}
            # A retry after a failed check sometimes repeats the query with a small LIMIT of
            # its own. The user keeps the fuller table.
            if (
                state.get("reflections")
                and state.get("truncated")
                and len(update["rows"]) < len(state["rows"])
                and same_but_limit(update["sql"], state["sql"])
            ):
                update = {}
            break
    return update


def turn_results(messages: list) -> list[list[dict]]:
    """Every successful run_sql result of the current turn, oldest first."""
    return [
        m.artifact["rows"]
        for m in messages[turn_start(messages) :]
        if isinstance(m, ToolMessage) and m.name == "run_sql" and m.artifact
    ]


def turn_tool_text(messages: list) -> list[str]:
    """The text of every tool output of the current turn (what the model has read)."""
    return [m.text for m in messages[turn_start(messages) :] if isinstance(m, ToolMessage)]


_SQL_IN_TEXT = re.compile(r"```sql|^\s*(SELECT|WITH)\s", re.IGNORECASE | re.MULTILINE)


def route_after_agent(state: AgentState) -> Literal["tools", "nudge", "reflect", "__end__"]:
    last = state["messages"][-1]
    if isinstance(last, AIMessage) and last.tool_calls:
        return "tools"
    s = get_settings()
    within_budget = state.get("llm_calls", 0) < s.max_agent_steps - 1
    if not state.get("rows") and within_budget and _SQL_IN_TEXT.search(last.text or ""):
        return "nudge"
    if (
        s.reflection != "off"
        and state.get("rows") is not None  # a query ran this turn: there is something to check
    ):
        return "reflect"
    return END


def escalation_model():
    """The stronger model for retries and reviews, or None if there is none configured."""
    label = get_settings().escalation_model
    return get_chat_model(resolve_model_id(label)) if label else None


async def reflect(
    state: AgentState, runtime: Runtime[AgentContext]
) -> Command[Literal["agent", "__end__"]]:
    """Review the answer; send a problem back to the agent (once), or let the answer out."""
    s = get_settings()
    answer = state["messages"][-1].text or ""
    args = (question_of(state), state.get("sql"), state.get("rows"), answer)
    count = state.get("reflections", 0) + 1
    # The answer may quote anything the agent read this turn, not only the last result.
    results, tool_text = turn_results(state["messages"]), turn_tool_text(state["messages"])
    if count > s.max_reflections or state.get("llm_calls", 0) >= s.max_agent_steps - 1:
        # No try left: numbers that are still wrong get a note, so the user knows.
        rows = [state["rows"]] if state.get("rows") else []
        text = with_note(answer, [*results, *rows], args[0], args[1] or "", *tool_text)
        if text == answer:
            return Command(goto=END)
        noted = state["messages"][-1].model_copy(update={"content": text})  # same id: replaces
        return Command(goto=END, update={"messages": [noted]})
    seen = {"earlier": results, "seen": tool_text}
    problem, source = check(*args, **seen), "checks"
    if problem is None and s.reflection == "critic" and state.get("rows"):
        # A stronger critic catches more of the small model's mistakes than self-review.
        critic = escalation_model() or runtime.context.model
        problem, source = await critique(critic, *args), "critic"
    if problem is None:
        return Command(goto=END, update={"reflections": count})
    escalate = bool(s.escalation_model) and not state.get("escalated")
    review = {"check": source, "problem": problem}
    if escalate:
        review["escalated_to"] = s.escalation_model
    feedback = HumanMessage(
        f"Review of your draft answer: {problem}\nFix the query if needed (run_sql), then "
        "write the final answer to the user's question. The user has seen neither the draft "
        "nor this review: answer as if for the first time, without mentioning or apologising "
        "for either.",
        name=HARNESS,
        additional_kwargs={"reflection": review},
    )
    return Command(
        goto="agent",
        update={
            "messages": [feedback],
            "reflections": count,
            "escalated": bool(state.get("escalated")) or escalate,
        },
    )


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
    toolset = toolset or local_toolset()
    tools = toolset.sql_agent_tools()

    async def agent(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
        return await agent_step(state, runtime, tools)

    builder = StateGraph(AgentState, context_schema=AgentContext)
    builder.add_node("recall", recall)
    builder.add_node("agent", agent)
    builder.add_node("tools", ToolNode(tools, awrap_tool_call=traced_tool_call))
    builder.add_node("record_results", record_results)
    builder.add_node("nudge", nudge)
    builder.add_node("reflect", reflect)

    builder.add_node("cached_sql", cached_sql)
    builder.add_edge(START, "recall")
    builder.add_conditional_edges("recall", route_after_recall)
    builder.add_edge("cached_sql", "tools")
    if "search_tables" in toolset.tools:
        search = make_retrieve_schema(toolset.tools["search_tables"])
        # Node cache (Phase 8): the same question searches the schema only once.
        policy = CachePolicy(
            key_func=lambda state: f"{get_settings().schema_retrieval}:{question_of(state)}",
            ttl=3600,
        )
        builder.add_node("retrieve_schema", search, cache_policy=policy)
    else:
        builder.add_node("retrieve_schema", lambda _: {"schema_hint": ""})
    if "lookup_glossary" in toolset.tools:
        builder.add_node("glossary", glossary)
        builder.add_conditional_edges("retrieve_schema", route_after_schema)
        builder.add_edge("glossary", "tools")
    else:
        builder.add_edge("retrieve_schema", "agent")
    # Like the prebuilt `tools_condition`, plus the unexecuted-SQL check.
    builder.add_conditional_edges("agent", route_after_agent)
    builder.add_edge("nudge", "agent")
    builder.add_edge("tools", "record_results")
    builder.add_edge("record_results", "agent")
    return builder.compile(checkpointer=checkpointer, store=store, cache=InMemoryCache())


def new_turn(question: str) -> dict:
    """Graph input for one user turn: append the question, reset the per-turn fields."""
    return {
        "messages": [HumanMessage(question)],
        "question": question,
        "sql": None,
        "rows": None,
        "truncated": False,
        "llm_calls": 0,
        "schema_hint": "",
        "reflections": 0,
        "escalated": False,
    }


# Stateless graph for scripts and tests; the API compiles one with Postgres memory.
graph = build_graph()
