"""HTTP and WebSocket behaviour: auth, CORS, input checks and saved-report reuse."""
import asyncio

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import backend.main as main
import backend.supabase_client as sc


@pytest.fixture
def client(monkeypatch):
    def fake_verify(token):
        if token != "good":
            raise HTTPException(status_code=401, detail="Invalid auth token")
        return type("User", (), {"id": "user-1"})()

    monkeypatch.setattr(main, "verify_token", fake_verify)
    return TestClient(main.app)


def test_health(client):
    assert client.get("/api/health").json()["status"] == "healthy"


def test_cors_allows_only_configured_origins(client):
    ok = client.options("/api/health", headers={"Origin": "http://localhost:5173",
                                                "Access-Control-Request-Method": "GET"})
    bad = client.options("/api/health", headers={"Origin": "https://evil.example",
                                                 "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert bad.status_code == 400


def test_research_requires_a_token(client):
    assert client.post("/api/research", json={"query": "x"}).status_code in (401, 403)


@pytest.mark.parametrize("message, reason", [
    ({"type": "start", "token": "bad", "query": "q"}, "Invalid auth token"),
    ({"type": "start", "token": "good", "query": "  "}, "Expected {type: start, token, query}"),
    ({"type": "other", "token": "good", "query": "q"}, "Expected {type: start, token, query}"),
])
def test_websocket_rejects_bad_starts(client, message, reason):
    with client.websocket_connect("/ws/research") as ws:
        ws.send_json(message)
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == 1008
    assert closed.value.reason == reason


def test_repeated_question_returns_saved_report(monkeypatch):
    saved = {"id": "t1", "query": "What is CRISPR?", "report": "# Saved",
             "analysis": "## Visualization Data\n```json\n[{\"label\": \"x\", \"value\": 2}]\n```"}
    monkeypatch.setattr(sc, "find_recent_report",
                        lambda uid, q, tok, **k: saved if " ".join(q.lower().split()) == "what is crispr?" else None)

    async def must_not_run(*a, **k):
        raise AssertionError("the pipeline should not run for a saved question")

    monkeypatch.setattr(main, "run_research", must_not_run)
    events = []

    async def emit(e):
        events.append(e)

    asyncio.run(main.execute_research("  what is   CRISPR? ", "user-1", "tok", emit))
    done = events[-1]
    assert done["agent"] == "complete" and done["cached"] is True
    assert done["report"] == "# Saved" and done["chart_data"] == [{"label": "x", "value": 2}]


def test_websocket_plan_review_round_trip(client, monkeypatch):
    monkeypatch.setattr(sc, "find_recent_report", lambda *a, **k: None)
    monkeypatch.setattr(sc, "log_research_task", lambda *a: {"id": "t9"})
    monkeypatch.setattr(sc, "update_research_task", lambda *a: None)

    async def fake_run(query, progress_callback, review_plan=None, **kwargs):
        decision = await review_plan({"sub_tasks": [{"title": "A", "search_queries": ["q"]}]})
        return {"report": f"used {decision['plan']['sub_tasks'][0]['search_queries'][0]}"}

    monkeypatch.setattr(main, "run_research", fake_run)
    with client.websocket_connect("/ws/research") as ws:
        ws.send_json({"type": "start", "token": "good", "query": "q", "review_plan": True})
        assert ws.receive_json()["agent"] == "run"                   # started
        review = ws.receive_json()
        assert review["status"] == "review" and review["plan"]["sub_tasks"][0]["title"] == "A"
        edited = review["plan"]
        edited["sub_tasks"][0]["search_queries"] = ["edited"]
        ws.send_json({"type": "plan", "plan": edited})
        done = ws.receive_json()
    assert done["agent"] == "complete" and done["report"] == "used edited"
