from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_reports_status():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_chat_placeholder_keeps_ui_contract():
    r = client.post("/chat", json={"query": "How many films?", "locale": "en"})
    assert r.status_code == 200
    body = r.json()
    assert body["queryResult"] is False
    assert "How many films?" in body["query"]
