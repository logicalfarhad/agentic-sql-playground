r"""The Phase 1 SQL agent: a hand-built ReAct loop in LangGraph.

    START -> agent --(tool calls)--------> tools -> record_results -> agent -> ...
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
  * Output check: weaker models often *write* SQL in their answer instead of calling
    `run_sql`. The router catches that and sends the model back with a correction - a tiny
    example of the "validate the output, then retry" harness pattern.
  * Step budget: a hard cap on LLM calls so a confused model can't loop forever; when it
    is hit the agent must answer with what it has. `recursion_limit` is the backstop.
"""

import re
from dataclasses import dataclass
from typing import Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.runtime import Runtime

from app.agent.tools import TOOLS
from app.config import get_settings

SYSTEM_PROMPT = """You are a careful data analyst for a DVD-rental company. You answer questions \
by querying its PostgreSQL database (the Pagila dataset) with the tools you have.

How to work:
1. If the question is small talk or not about the data, just answer briefly - no tools.
2. Call `list_tables` to see what exists.
3. If the question uses a business term (revenue, active customers, rentals, ...), call
   `lookup_glossary` and follow the official definition.
4. Call `describe_table` for every table you will use, to get exact column names, value
   formats and join paths. Never guess column names.
5. Call `run_sql` with ONE PostgreSQL SELECT. Prefer readable column aliases, ORDER BY for
   rankings, and LIMIT for "top N" questions.
6. If `run_sql` returns an ERROR, read it, fix the query and retry. If the result is empty
   or looks wrong (e.g. case mismatch in a filter), investigate and retry.
7. Finish with a short answer (2-5 sentences) stating the key numbers. Do not paste the
   whole table - the user already sees the full result next to your answer. Do not include
   the SQL in your answer.

Reply in {language}."""

LANGUAGES = {"en": "English", "de": "German"}


@dataclass
class AgentContext:
    model: BaseChatModel
    locale: str = "en"


class AgentState(MessagesState):
    sql: str | None
    rows: list[dict] | None
    llm_calls: int


async def agent(state: AgentState, runtime: Runtime[AgentContext]) -> dict:
    """Ask the LLM what to do next: call tools, or answer."""
    ctx = runtime.context
    llm_calls = state.get("llm_calls", 0)
    budget = get_settings().max_agent_steps
    language = LANGUAGES.get(ctx.locale.split("-")[0], "English")
    messages = [SystemMessage(SYSTEM_PROMPT.format(language=language)), *state["messages"]]

    over_budget = llm_calls >= budget - 1
    if over_budget:
        messages.append(
            HumanMessage(
                "You have reached your tool-call budget. Do not call any more tools; "
                "answer now with what you have found so far."
            )
        )

    response = await ctx.model.bind_tools(TOOLS).ainvoke(messages)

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
                "then answer from its result."
            )
        ]
    }


def build_graph():
    builder = StateGraph(AgentState, context_schema=AgentContext)
    builder.add_node("agent", agent)
    builder.add_node("tools", ToolNode(TOOLS))
    builder.add_node("record_results", record_results)
    builder.add_node("nudge", nudge)

    builder.add_edge(START, "agent")
    # Like the prebuilt `tools_condition`, plus the unexecuted-SQL check.
    builder.add_conditional_edges("agent", route_after_agent)
    builder.add_edge("nudge", "agent")
    builder.add_edge("tools", "record_results")
    builder.add_edge("record_results", "agent")
    return builder.compile()


graph = build_graph()
