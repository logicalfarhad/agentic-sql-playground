"""Phase 5: the database tools as an MCP server, and the agent using them over MCP.

The client side talks to the real server object through an in-memory MCP transport - the
same JSON-RPC messages as stdio or HTTP, without a subprocess or a port.
"""

from contextlib import asynccontextmanager

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langchain_mcp_adapters.tools import load_mcp_tools
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from mcp.shared.memory import create_connected_server_and_client_session

from app import main
from app.agent.context import AgentContext
from app.agent.graph import build_graph, new_turn
from app.agent.toolset import mcp_toolset
from app.mcp_server import mcp
from tests.conftest import tool_call

CROSS_JOIN = "SELECT COUNT(*) AS n FROM rental r, payment p"


@asynccontextmanager
async def mcp_session():
    async with create_connected_server_and_client_session(mcp._mcp_server) as session:
        yield session


async def test_server_lists_read_only_tools_resources_and_prompt():
    async with mcp_session() as s:
        tools = {t.name: t for t in (await s.list_tools()).tools}
        resources = {str(r.uri) for r in (await s.list_resources()).resources}
        prompts = {p.name for p in (await s.list_prompts()).prompts}

    assert set(tools) == {
        "list_tables",
        "search_tables",
        "describe_table",
        "lookup_glossary",
        "find_values",
        "explain_sql",
        "run_sql",
    }
    assert all(t.annotations.readOnlyHint for t in tools.values())
    # Same docstring as the in-process tool: the description is the tool's prompt.
    assert "Always describe every table" in tools["describe_table"].description
    assert resources == {"pagila://schema", "pagila://semantic-layer"}
    assert prompts == {"answer_question"}


async def test_server_run_sql_guards_and_returns_json_numbers():
    async with mcp_session() as s:
        ok = await s.call_tool(
            "run_sql", {"sql": "SELECT name, 1.5::numeric AS price FROM category ORDER BY 1"}
        )
        refused = await s.call_tool("run_sql", {"sql": "DELETE FROM film"})
        plan = await s.call_tool("explain_sql", {"sql": CROSS_JOIN})

    assert not ok.isError
    assert ok.structuredContent["sql"].endswith("LIMIT 200")  # the server adds the LIMIT
    assert ok.structuredContent["rows"][0] == {"name": "Action", "price": 1.5}  # not "1.5"
    # The server validates itself - it never trusts the host to have done it.
    assert refused.isError
    assert "query rejected before execution" in refused.content[0].text
    assert plan.structuredContent["estimated_cost"] > 100_000


async def test_schema_resource_hides_columns_the_role_cannot_read():
    async with mcp_session() as s:
        result = await s.read_resource("pagila://schema")
    text = result.contents[0].text
    assert '"table": "film"' in text
    assert "password" not in text  # staff.password has no SELECT grant


async def test_agent_answers_with_tools_discovered_over_mcp(make_model):
    async with mcp_session() as s:
        toolset = mcp_toolset(await load_mcp_tools(s), source="mcp test")
        graph = build_graph(toolset=toolset)
        model = make_model(
            [
                tool_call("list_tables", {}, "c1"),
                tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM film"}, "c2"),
                AIMessage("There are 1000 films."),
            ]
        )
        result = await graph.ainvoke(new_turn("How many films?"), context=AgentContext(model))

    tool_results = [m for m in result["messages"] if m.type == "tool"]
    assert "Tables:" in tool_results[0].text  # list_tables ran on the server
    assert result["rows"] == [{"n": 1000}]
    assert result["sql"].endswith("LIMIT 200")


async def test_approval_gate_stays_in_the_host_when_tools_are_remote(make_model):
    async with mcp_session() as s:
        toolset = mcp_toolset(await load_mcp_tools(s), source="mcp test")
        graph = build_graph(checkpointer=InMemorySaver(), toolset=toolset)
        model = make_model([tool_call("run_sql", {"sql": CROSS_JOIN}, "c1"), AIMessage("Counted.")])
        config = {"configurable": {"thread_id": "t1"}}
        ctx = AgentContext(model)

        paused = await graph.ainvoke(new_turn("count everything"), config, context=ctx)
        (pending,) = paused["__interrupt__"]
        assert pending.value["type"] == "sql_approval"
        assert pending.value["estimated_cost"] > 100_000  # cost came from explain_sql

        done = await graph.ainvoke(
            Command(resume={pending.id: {"action": "edit", "sql": "SELECT 7 AS n"}}),
            config,
            context=ctx,
        )
    assert done["rows"] == [{"n": 7}]


async def test_server_errors_reach_the_model_as_tool_errors(make_model):
    async with mcp_session() as s:
        toolset = mcp_toolset(await load_mcp_tools(s), source="mcp test")
        graph = build_graph(toolset=toolset)
        model = make_model(
            [tool_call("run_sql", {"sql": "SELECT nope FROM film"}, "c1"), AIMessage("Sorry.")]
        )
        result = await graph.ainvoke(new_turn("q"), context=AgentContext(model))
    error = next(m for m in result["messages"] if m.type == "tool")
    assert 'column "nope" does not exist' in error.text


async def test_extra_server_tools_are_offered_to_the_model():
    @tool
    def top_customers() -> str:
        """A tool only the server has."""
        return "..."

    async with mcp_session() as s:
        toolset = mcp_toolset([*await load_mcp_tools(s), top_customers], source="mcp test")
    names = [t.name for t in toolset.sql_agent_tools()]
    assert names[-1] == "top_customers"
    assert "explain_sql" not in names  # gated tools are wrapped, not handed out


def test_missing_server_tools_fail_fast():
    with pytest.raises(RuntimeError, match="missing tools"):
        mcp_toolset([], source="mcp test")


async def test_unreachable_mcp_server_falls_back_to_local_tools(monkeypatch):
    settings = main.get_settings()
    monkeypatch.setattr(settings, "tool_source", "mcp")
    monkeypatch.setattr(settings, "mcp_url", "http://127.0.0.1:9/mcp")
    toolset = await main._load_toolset()
    assert toolset.source.startswith("local (MCP server")
    assert toolset.tools["run_sql"].name == "run_sql"
