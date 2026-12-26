"""Phase 3b: the swarm variant - direct handoffs, shared history, sticky active agent."""

from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.context import AgentContext
from app.agent.swarm import build_swarm, swarm_result, swarm_turn
from tests.conftest import tool_call

SQL = "SELECT name, category_id AS n FROM category ORDER BY 2 DESC"
CONFIG = {"configurable": {"thread_id": "s1"}}


async def ask(graph, model, question):
    before = (await graph.aget_state(CONFIG)).values.get("active_agent", "sql_agent")
    state = await graph.ainvoke(
        swarm_turn(question, before), CONFIG, context=AgentContext(model=model)
    )
    return swarm_result(state)


async def test_sql_agent_hands_off_to_analyst_and_analyst_stays_active(make_model):
    model = make_model(
        [
            # turn 1: sql_agent queries, then hands off; analyst explains
            tool_call("run_sql", {"sql": SQL}, "c1"),
            tool_call("transfer_to_analyst", {"reason": "explain the ranking"}, "c2"),
            tool_call("summarize_result", {}, "c3"),
            AIMessage("Travel ranks first."),
            # turn 2: the follow-up goes straight to the analyst (sticky), who needs new data
            tool_call("transfer_to_sql_agent", {"reason": "needs a new query"}, "c4"),
            tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM film"}, "c5"),
            AIMessage("There are 1000 films."),
        ]
    )
    graph = build_swarm(model, checkpointer=InMemorySaver())

    first = await ask(graph, model, "Rank the categories and explain")
    assert first["route"] == ["sql_agent", "analyst"]
    assert first["answer"] == "Travel ranks first."
    assert len(first["rows"]) == 16 and first["chart"]["chart_type"] == "bar"
    assert "summarize_result" in [t["tool"] for t in first["trace"]]

    state = (await graph.aget_state(CONFIG)).values
    assert state["active_agent"] == "analyst"
    # Shared context: the tool calls of both agents are in the one history.
    assert any(m.type == "tool" and m.name == "run_sql" for m in state["messages"])

    second = await ask(graph, model, "How many films are there?")
    assert second["route"] == ["analyst", "sql_agent"]
    assert second["rows"] == [{"n": 1000}]


async def test_swarm_answers_are_checked(make_model):
    model = make_model(
        [
            tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM film"}, "c1"),
            AIMessage("There are 1,100 films."),
            AIMessage("There are 1,000 films."),
            # turn 2: small talk has no result to compare with
            AIMessage("I can answer 1,234 kinds of questions."),
        ]
    )
    graph = build_swarm(model, checkpointer=InMemorySaver())
    result = await ask(graph, model, "How many films are there?")
    assert result["answer"] == "There are 1,000 films."
    assert [t["tool"] for t in result["trace"]] == ["run_sql", "reflect:checks"]
    result = await ask(graph, model, "What can you do?")
    assert result["answer"] == "I can answer 1,234 kinds of questions."


async def test_analyst_without_data_gets_an_error_it_can_act_on(make_model):
    model = make_model(
        [
            tool_call("transfer_to_analyst", {"reason": "explain"}, "c1"),
            tool_call("summarize_result", {}, "c2"),
            AIMessage("I need data first."),
        ]
    )
    graph = build_swarm(model, checkpointer=InMemorySaver())
    result = await ask(graph, model, "Explain it")
    tool_out = next(t for t in result["trace"] if t["tool"] == "summarize_result")
    assert tool_out["ok"] is False


def test_api_runs_swarm_mode_and_learns_from_it(make_model, monkeypatch):
    from fastapi.testclient import TestClient

    from app import main

    model = make_model(
        [
            tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM film"}, "c1"),
            AIMessage("1000 films."),
        ]
    )
    monkeypatch.setattr(main, "get_chat_model", lambda _id: model)
    if hasattr(main.app.state, "graph"):
        del main.app.state.graph
    client = TestClient(main.app)
    body = client.post(
        "/chat", json={"query": "How many films?", "mode": "swarm", "user_id": "sw"}
    ).json()
    assert body["mode"] == "swarm" and body["route"] == ["sql_agent"]
    assert body["queryResult"] == [{"n": 1000}]
    saved = client.post(
        "/feedback",
        json={
            "thread_id": body["thread_id"],
            "checkpoint_id": body["checkpoint_id"],
            "mode": "swarm",
            "user_id": "sw",
        },
    )
    assert saved.json()["question"] == "How many films?"


async def test_calling_another_agents_tool_is_reported_as_failed(make_model):
    model = make_model(
        [
            tool_call("transfer_to_analyst", {"reason": "explain"}, "c1"),
            tool_call("run_sql", {"sql": "SELECT 1"}, "c2"),  # analyst doesn't have run_sql
            tool_call("transfer_to_sql_agent", {"reason": "needs data"}, "c3"),
            AIMessage("Done."),
        ]
    )
    graph = build_swarm(model, checkpointer=InMemorySaver())
    result = await ask(graph, model, "Explain revenue")
    run_sql = next(t for t in result["trace"] if t["tool"] == "run_sql")
    assert run_sql["ok"] is False
    assert result["route"] == ["sql_agent", "analyst", "sql_agent"]
