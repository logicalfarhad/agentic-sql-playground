from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app import main
from app.main import app
from tests.conftest import tool_call, via_sql

client = TestClient(app)


def test_health_reports_status():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_models_lists_default():
    body = client.get("/models").json()
    assert body["default"] in body["models"]


def test_chat_returns_answer_rows_sql_and_trace(make_model, monkeypatch):
    model = make_model(
        via_sql(
            tool_call("run_sql", {"sql": "SELECT name, 1.5::numeric AS x FROM category"}, "c1"),
            AIMessage("Action is one of 16 categories."),
        )
    )
    monkeypatch.setattr(main, "get_chat_model", lambda _id: model)

    r = client.post("/chat", json={"query": "List categories", "model": "Gemma4 (LOCAL)"})
    assert r.status_code == 200
    body = r.json()
    assert body["query"] == "Action is one of 16 categories."
    assert len(body["queryResult"]) == 16
    assert body["queryResult"][0]["x"] == 1.5  # Decimal sent as a number, not "1.5"
    assert body["sql"].startswith("SELECT name")
    assert [(t["tool"], t["ok"]) for t in body["trace"]] == [("run_sql", True)]
    assert body["model"] == "Gemma4 (LOCAL)"
    assert body["route"] == ["sql_agent"]


def test_chat_rejects_unknown_model():
    r = client.post("/chat", json={"query": "hi", "model": "no-such-model"})
    assert r.status_code == 400
