"""Phase 3b: the same team as a *swarm* - agents hand off to each other directly.

    START --(active_agent)--> sql_agent <--handoff--> analyst <--handoff--> profiler
                                  \\_____________________handoff____________/

Compare with supervisor.py:

  Supervisor                              Swarm
  ----------                              -----
  central LLM router decides every step    the active agent decides, by calling a
                                           `transfer_to_<agent>` tool
  workers report back, isolated context    agents share one message history (incl. tool calls)
  every turn starts at the supervisor      a turn starts at the agent that was active last
                                           (`active_agent` is checkpointed)
  +1 LLM call per hop, easy to budget      fewer hops; flow harder to predict and to limit

A handoff is just a tool that returns `Command(goto=<agent>, graph=Command.PARENT)`: it
leaves the agent's own graph and tells the *parent* swarm graph where to go next. This is
the mechanism the `langgraph-swarm` package wraps; it is written out here to show it.

The agents are prebuilt `create_agent` ReAct agents. The trade-off vs the hand-built SQL
graph: no few-shot recall, no unexecuted-SQL nudge, no step budget (only recursion_limit).
"""

import json
from typing import Annotated, Literal

from langchain.agents import AgentState, create_agent
from langchain.tools import ToolRuntime
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import START, StateGraph
from langgraph.store.base import BaseStore
from langgraph.types import Command
from pydantic import Field

from app.agent.context import AgentContext
from app.agent.graph import tool_trace, turn_results, turn_start
from app.agent.number_check import NumberCheck
from app.agent.toolset import Toolset, local_toolset
from app.agent.workers import fallback_chart, profile_table, summarize_rows

AGENTS = ("sql_agent", "analyst", "profiler")
DEFAULT_AGENT = "sql_agent"


class SwarmState(AgentState):
    # Which agent handles the next message. Checkpointed, so a follow-up question goes
    # straight back to whoever was talking last - the defining trait of a swarm.
    active_agent: str
    # Who was active when the current turn began (for the route; survives interrupts).
    turn_started_with: str


def make_handoff_tool(agent: str, when: str):
    @tool(f"transfer_to_{agent}", description=f"Hand the conversation to the {agent}. {when}")
    def handoff(
        reason: Annotated[str, Field(description="One sentence: what they should do")],
        runtime: ToolRuntime[AgentContext, SwarmState],
    ) -> Command:
        done = ToolMessage(
            f"Transferred to {agent}: {reason}",
            tool_call_id=runtime.tool_call_id,
            name=f"transfer_to_{agent}",
        )
        return Command(
            goto=agent,
            graph=Command.PARENT,  # jump out of this agent's graph into the swarm graph
            # The receiving agent sees the whole conversation, incl. this handoff.
            update={"messages": [*runtime.state["messages"], done], "active_agent": agent},
        )

    return handoff


TO_SQL = make_handoff_tool("sql_agent", "When new data must be queried from the database.")
TO_ANALYST = make_handoff_tool(
    "analyst", "When a query result needs explaining: trends, outliers, comparisons, 'why'."
)
TO_PROFILER = make_handoff_tool(
    "profiler", "When the user asks to check data quality or profile whole tables."
)


def _latest_rows(messages: list) -> list[dict]:
    for m in reversed(messages):
        if isinstance(m, ToolMessage) and m.name == "run_sql" and m.artifact:
            return m.artifact["rows"]
    return []


@tool
def summarize_result(runtime: ToolRuntime[AgentContext, SwarmState]) -> str:
    """Statistics (sum, min/max, highest/lowest, shares, change) of the latest query result,
    computed in code. Quote only these numbers."""
    rows = _latest_rows(runtime.state["messages"])
    if not rows:
        return "ERROR: there is no query result yet - transfer to sql_agent first."
    return json.dumps(summarize_rows(rows), default=str)


def quotable_results(state: dict) -> list[list[dict]]:
    """This turn's query results. The analyst may also explain an earlier turn's result."""
    messages = state["messages"]
    if results := turn_results(messages):
        return results
    turn = messages[turn_start(messages) :]
    explained = any(isinstance(m, ToolMessage) and m.name == "summarize_result" for m in turn)
    return [_latest_rows(messages)] if explained else []


PROMPTS = {
    "sql_agent": """You are the SQL specialist of a data team for a DVD-rental company \
(PostgreSQL, Pagila dataset). Explore with list_tables / lookup_glossary / find_values / \
describe_table, then answer with run_sql. Never guess column names. Answer in 2-4 sentences \
with the key numbers. If the user wants an explanation or interpretation of a result, run \
the query and then transfer to the analyst. For data-quality checks transfer to the profiler.""",
    "analyst": """You are the business analyst of a data team. Call summarize_result and \
explain the latest result: main finding, outliers, trend, one sensible next question. Quote \
only numbers from summarize_result. If new or different data is needed (another filter, \
grouping or time range), transfer to sql_agent - you cannot query the database.""",
    "profiler": """You are the data-quality profiler. Use list_tables and profile_table on \
the tables the user asks about; report missing values and suspicious values concisely. For \
questions about the business data itself, transfer to sql_agent.""",
}


def agent_tools(toolset: Toolset) -> dict[str, list]:
    """Each agent's tools: database tools from the toolset (local or MCP) + handoffs."""
    return {
        "sql_agent": [
            *toolset.pick(
                "ask_user", "list_tables", "lookup_glossary", "find_values", "describe_table"
            ),
            toolset.tools["run_sql"],
            TO_ANALYST,
            TO_PROFILER,
        ],
        "analyst": [summarize_result, TO_SQL],
        "profiler": [toolset.tools["list_tables"], profile_table, TO_SQL],
    }


def build_swarm(
    model: BaseChatModel,
    checkpointer: BaseCheckpointSaver | None = None,
    store: BaseStore | None = None,
    toolset: Toolset | None = None,
):
    """Compiled per request: prebuilt agents bind the chat model when they are created."""
    tools = agent_tools(toolset or local_toolset())
    builder = StateGraph(SwarmState, context_schema=AgentContext)
    for name in AGENTS:
        agent = create_agent(
            model,
            tools=tools[name],
            system_prompt=f"{PROMPTS[name]}\nReply in English.",
            middleware=[NumberCheck(quotable_results)],
            state_schema=SwarmState,
            context_schema=AgentContext,
            name=name,
        )
        # `destinations` only tells LangGraph (and the graph drawing) where handoffs can go.
        targets = tuple(
            t.name.removeprefix("transfer_to_")
            for t in tools[name]
            if t.name.startswith("transfer_to_")
        )
        builder.add_node(name, agent, destinations=targets)

    def start_at_active(state: SwarmState) -> Literal["sql_agent", "analyst", "profiler"]:
        active = state.get("active_agent")
        return active if active in AGENTS else DEFAULT_AGENT

    builder.add_conditional_edges(START, start_at_active)
    return builder.compile(checkpointer=checkpointer, store=store)


def swarm_turn(question: str, started_with: str) -> dict:
    """Input for one user turn. The outcome is read from the history afterwards."""
    return {"messages": [HumanMessage(question)], "turn_started_with": started_with}


def swarm_result(state: dict) -> dict:
    """Pull the turn's outcome out of the shared message history."""
    started_with = state.get("turn_started_with") or DEFAULT_AGENT
    messages = state["messages"]
    turn = messages[turn_start(messages) :]
    tool_msgs = [m for m in turn if isinstance(m, ToolMessage)]
    sql, rows, truncated = None, None, False
    for m in tool_msgs:
        if m.name == "run_sql" and m.artifact:
            sql, rows = m.artifact["sql"], m.artifact["rows"]
            truncated = m.artifact.get("truncated", False)  # older threads lack it
    if rows is None:
        profiles = [m.artifact for m in tool_msgs if m.name == "profile_table" and m.artifact]
        rows = profiles[-1] if profiles else None
    handoffs = [
        m.name.removeprefix("transfer_to_")
        for m in tool_msgs
        if (m.name or "").startswith("transfer_to_")
    ]
    chart = fallback_chart(rows, "") if sql and rows else None
    return {
        "question": turn[0].text if turn else "",
        "answer": messages[-1].text,
        "sql": sql,
        "rows": rows,
        "truncated": truncated,
        "trace": tool_trace(messages),
        "route": [started_with, *handoffs],
        "chart": chart.model_dump() if chart else None,
    }
