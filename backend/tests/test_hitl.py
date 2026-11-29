"""Phase 4: human-in-the-loop - approval gates, SQL editing, clarifying questions, time travel."""

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app import main
from tests.conftest import tool_call, via_sql

CROSS_JOIN = "SELECT COUNT(*) AS n FROM rental r, payment p"  # planner cost ~16M
CHEAP = "SELECT COUNT(*) AS n FROM film"


@pytest.fixture
def client_for(make_model, monkeypatch):
    def _make(script):
        model = make_model(script)
        monkeypatch.setattr(main, "get_chat_model", lambda _id: model)
        if hasattr(main.app.state, "graph"):
            del main.app.state.graph
        return TestClient(main.app)

    return _make


def resume(client, chat, value, **extra):
    return client.post(
        "/resume",
        json={
            "thread_id": chat["thread_id"],
            "interrupt_id": chat["interrupt"]["id"],
            "value": value,
            **extra,
        },
    ).json()


def test_expensive_query_waits_for_approval_then_runs(client_for):
    client = client_for(
        via_sql(tool_call("run_sql", {"sql": CROSS_JOIN}, "c1"), AIMessage("Done."))
    )
    chat = client.post("/chat", json={"query": "count everything"}).json()
    assert chat["status"] == "interrupted"
    assert chat["interrupt"]["type"] == "sql_approval"
    assert chat["interrupt"]["estimated_cost"] > 100_000
    assert "LIMIT" in chat["interrupt"]["sql"]

    # Edit instead of approving: the user's (cheap) query runs in its place.
    done = resume(client, chat, {"action": "edit", "sql": CHEAP})
    assert done["status"] == "done"
    assert done["queryResult"] == [{"n": 1000}]
    assert done["sql"].startswith("SELECT COUNT(*) AS n FROM film")


def test_rejected_query_is_not_run(client_for):
    client = client_for(
        via_sql(tool_call("run_sql", {"sql": CROSS_JOIN}, "c1"), AIMessage("OK, I won't."))
    )
    chat = client.post("/chat", json={"query": "count everything"}).json()
    done = resume(client, chat, {"action": "reject", "comment": "too slow"})
    assert done["queryResult"] is False and done["sql"] is None
    assert done["trace"][0]["tool"] == "run_sql"


def test_cheap_queries_run_without_asking_unless_review_is_on(client_for):
    client = client_for(
        [
            *via_sql(tool_call("run_sql", {"sql": CHEAP}, "c1"), AIMessage("1000.")),
            *via_sql(tool_call("run_sql", {"sql": CHEAP}, "c2"), AIMessage("1000.")),
        ]
    )
    assert client.post("/chat", json={"query": "films?"}).json()["status"] == "done"
    chat = client.post("/chat", json={"query": "films?", "review_sql": True}).json()
    assert chat["status"] == "interrupted"
    assert resume(client, chat, {"action": "approve"}, review_sql=True)["queryResult"] == [
        {"n": 1000}
    ]


def test_clarifying_question_answer_reaches_the_agent(client_for):
    client = client_for(
        via_sql(
            tool_call(
                "ask_user",
                {"question": "Best by what?", "options": ["revenue", "rentals"]},
                "c1",
            ),
            tool_call("run_sql", {"sql": CHEAP}, "c2"),
            AIMessage("Top customers by revenue: ..."),
        )
    )
    chat = client.post("/chat", json={"query": "Who are our best customers?"}).json()
    assert chat["interrupt"]["type"] == "clarify"
    assert chat["interrupt"]["options"] == ["revenue", "rentals"]
    done = resume(client, chat, "revenue")
    assert done["status"] == "done"
    assert done["query"].startswith("Top customers")
    assert [t["tool"] for t in done["trace"]] == ["ask_user", "run_sql"]


def test_resume_with_unknown_interrupt_is_rejected(client_for):
    client = client_for(via_sql(AIMessage("hi")))
    chat = client.post("/chat", json={"query": "hi"}).json()
    r = client.post(
        "/resume", json={"thread_id": chat["thread_id"], "interrupt_id": "nope", "value": "x"}
    )
    assert r.status_code == 409


def test_time_travel_forks_from_an_earlier_turn(client_for):
    client = client_for(
        [
            *via_sql(AIMessage("Answer one.")),
            *via_sql(AIMessage("Answer two.")),
            *via_sql(AIMessage("Answer three (forked).")),
        ]
    )
    first = client.post("/chat", json={"query": "question one"}).json()
    client.post("/chat", json={"query": "question two", "thread_id": first["thread_id"]})
    history = client.get(f"/threads/{first['thread_id']}/history").json()
    assert [t["question"] for t in history] == ["question two", "question one"]

    fork = client.post(
        "/chat",
        json={
            "query": "question three",
            "thread_id": first["thread_id"],
            "fork_from": history[1]["checkpoint_id"],  # after "question one"
        },
    ).json()
    assert fork["query"] == "Answer three (forked)."
    state = main.app.state.graph.get_state({"configurable": {"thread_id": first["thread_id"]}})
    humans = [m.text for m in state.values["messages"] if m.type == "human"]
    assert humans == ["question one", "question three"]  # "question two" is on the old branch


def test_swarm_interrupt_resumes_with_the_right_route(client_for):
    client = client_for([tool_call("run_sql", {"sql": CROSS_JOIN}, "c1"), AIMessage("Counted.")])
    chat = client.post("/chat", json={"query": "count", "mode": "swarm"}).json()
    assert chat["interrupt"]["type"] == "sql_approval"
    done = resume(client, chat, {"action": "edit", "sql": CHEAP}, mode="swarm")
    assert done["route"] == ["sql_agent"] and done["queryResult"] == [{"n": 1000}]
