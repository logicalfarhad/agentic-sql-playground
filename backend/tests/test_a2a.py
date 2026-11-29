"""Phase 6: the Viz agent as a remote A2A service, and the supervisor delegating to it.

The A2A server runs in-process behind httpx's ASGI transport: real HTTP requests, JSON-RPC
and Agent Card discovery, without a port.
"""

import json

import httpx
import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from app import viz_agent
from app.agent import a2a_client
from app.agent.a2a_client import RemoteAgentError, ask_viz_agent
from app.agent.context import AgentContext
from app.agent.supervisor import build_supervisor, new_turn
from app.agent.workers import get_settings
from tests.conftest import route, scripted, tool_call

URL = "http://viz.test"
ROWS = [{"name": "Action", "n": 64}, {"name": "Drama", "n": 62}, {"name": "Music", "n": 51}]
SPEC = {"chart_type": "bar", "x": "name", "y": "n", "title": "Films", "description": "Films."}
CATEGORY_COUNTS = (
    "SELECT c.name, COUNT(*) AS n FROM category c JOIN film_category fc USING (category_id) "
    "GROUP BY c.name ORDER BY n DESC"
)


@pytest.fixture
def viz_service(monkeypatch):
    """The remote agent with a scripted model of its own, and an HTTP client to reach it."""

    def _make(*replies: AIMessage) -> httpx.AsyncClient:
        model = scripted(*replies)
        monkeypatch.setattr(viz_agent, "get_chat_model", lambda _id: model)
        app = viz_agent.create_app(URL)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=URL)

    return _make


async def test_agent_card_describes_skill_and_endpoint(viz_service):
    async with viz_service() as http:
        card = (await http.get("/.well-known/agent-card.json")).json()
    assert card["name"] == "viz-agent"
    assert card["skills"][0]["id"] == "choose-chart"
    assert card["supportedInterfaces"][0] == {
        "url": f"{URL}/a2a",
        "protocolBinding": "JSONRPC",
        "protocolVersion": "1.0",
    }


async def test_remote_agent_returns_validated_chart(viz_service):
    async with viz_service(AIMessage(json.dumps(SPEC))) as http:
        chart = await ask_viz_agent(URL, "films per category", ROWS, http=http)
    assert chart["chart_type"] == "bar" and chart["y"] == "n"


async def test_remote_agent_validates_its_own_model_output(viz_service):
    bad = {**SPEC, "y": "revenue"}  # a column that doesn't exist
    async with viz_service(AIMessage(json.dumps(bad))) as http:
        chart = await ask_viz_agent(URL, "films per category", ROWS, http=http)
    assert chart["y"] == "n"  # its rule-based fallback, not the hallucinated column


async def test_agent_without_a_usable_model_still_charts(monkeypatch):
    def no_key(_id):
        raise RuntimeError("Missing credentials")

    monkeypatch.setattr(viz_agent, "get_chat_model", no_key)
    app = viz_agent.create_app(URL)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=URL) as http:
        chart = await ask_viz_agent(URL, "films per category", ROWS, http=http)
    assert chart["chart_type"] == "bar" and chart["x"] == "name"  # rule-based


async def test_unusable_input_is_rejected(viz_service):
    async with viz_service() as http:
        with pytest.raises(RemoteAgentError, match="TASK_STATE_REJECTED.*at most 500"):
            await ask_viz_agent(URL, "q", [{"n": i} for i in range(501)], http=http)


async def _run_supervisor(host_replies, monkeypatch, ask):
    monkeypatch.setattr(get_settings(), "viz_agent_url", URL)
    monkeypatch.setattr(a2a_client, "ask_viz_agent", ask)
    graph = build_supervisor(InMemorySaver(), InMemoryStore())
    return await graph.ainvoke(
        new_turn("How many films per category?"),
        {"configurable": {"thread_id": "t1"}},
        context=AgentContext(model=scripted(*host_replies)),
    )


SQL_THEN_VIZ = [
    route("sql_agent"),
    tool_call("run_sql", {"sql": CATEGORY_COUNTS}, "c1"),
    AIMessage("Sports has the most films."),
    route("viz"),
]


async def test_supervisor_delegates_viz_to_remote_agent(viz_service, monkeypatch):
    pie = {**SPEC, "chart_type": "pie"}  # 16 slices: the host's own check turns it into bar
    async with viz_service(AIMessage(json.dumps(pie))) as http:

        async def ask(url, question, rows):
            return await ask_viz_agent(url, question, rows, http=http)

        # The host model makes no viz call: it only routes, then finishes.
        result = await _run_supervisor([*SQL_THEN_VIZ, route("FINISH")], monkeypatch, ask)

    assert result["route"] == ["sql_agent", "viz"]
    assert result["chart"]["chart_type"] == "bar"
    assert {"tool": "a2a:viz-agent", "args": {"url": URL}, "ok": True} in result["trace"]
    assert result["messages"][-1].text.endswith("(remote)")


async def test_remote_agent_down_falls_back_to_local_chart(monkeypatch):
    async def down(url, question, rows):
        raise httpx.ConnectError("connection refused")

    # The local fallback asks the host's own model for the spec.
    result = await _run_supervisor(
        [*SQL_THEN_VIZ, AIMessage(json.dumps(SPEC)), route("FINISH")], monkeypatch, down
    )
    assert result["chart"]["y"] == "n"
    assert {"tool": "a2a:viz-agent", "args": {"url": URL}, "ok": False} in result["trace"]
    assert result["messages"][-1].text.endswith("(local)")
