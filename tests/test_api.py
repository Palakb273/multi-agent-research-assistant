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


TASK = "11111111-2222-3333-4444-555555555555"
SHARE = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
AUTH = {"Authorization": "Bearer good"}


def test_share_link_round_trip(client, monkeypatch):
    calls = []
    monkeypatch.setattr(sc, "set_share", lambda t, tok, on=True: calls.append((t, tok, on)) or (SHARE if on else None))
    monkeypatch.setattr(sc, "get_shared_report", lambda s: {
        "query": "q", "report": "# R", "created_at": "2026-12-19",
        "analysis": 'x\n## Visualization Data\n```json\n[{"label": "a", "value": 1}]\n```'} if s == SHARE else None)

    assert client.post(f"/api/research/{TASK}/share").status_code in (401, 403)   # must log in
    assert client.post(f"/api/research/{TASK}/share", headers=AUTH).json() == {"share_id": SHARE}
    assert calls[-1] == (TASK, "good", True)                                     # uses the user's token (RLS)

    public = client.get(f"/api/shared/{SHARE}").json()                           # no login needed
    assert public["report"] == "# R" and public["chart_data"] == [{"label": "a", "value": 1}]
    assert "analysis" not in public                                              # only public fields

    assert client.delete(f"/api/research/{TASK}/share", headers=AUTH).json() == {"shared": False}


def test_share_rejects_bad_ids_and_other_users_reports(client, monkeypatch):
    monkeypatch.setattr(sc, "set_share", lambda *a, **k: False)                 # RLS: not this user's
    monkeypatch.setattr(sc, "get_shared_report", lambda s: None)
    assert client.post(f"/api/research/{TASK}/share", headers=AUTH).status_code == 404
    assert client.post("/api/research/not-a-uuid/share", headers=AUTH).status_code == 404
    assert client.get("/api/shared/' OR 1=1 --").status_code == 404
    assert client.get(f"/api/shared/{SHARE}").status_code == 404


def test_templates_are_listed_publicly(client):
    ids = [t["id"] for t in client.get("/api/templates").json()]
    assert ids[0] == "general" and {"market", "literature", "comparison", "policy"} <= set(ids)


def _background_setup(monkeypatch):
    saved, outcome = [], []
    monkeypatch.setattr(main, "verify_token", lambda t: type("User", (), {"id": "user-1"})())
    monkeypatch.setattr(sc, "find_recent_report", lambda *a, **k: None)
    monkeypatch.setattr(sc, "log_research_task", lambda *a: {"id": "t-bg"})
    monkeypatch.setattr(sc, "update_research_task", lambda task_id, updates, token: saved.append(dict(updates)))

    async def slow_run(query, progress_callback, **kwargs):
        try:
            await progress_callback("planner", "active")
            await asyncio.sleep(0.5)                       # still working when the browser leaves
            await progress_callback("planner", "done")
            outcome.append("finished")
            return {"report": "# Finished in the background", "plan": "p", "sources": "s",
                    "analysis": "a", "token_usage": {}}
        except asyncio.CancelledError:
            outcome.append("cancelled")
            raise

    monkeypatch.setattr(main, "run_research", slow_run)
    return saved, outcome


def _wait_for(condition, seconds=5.0):
    import time
    end = time.time() + seconds
    while time.time() < end and not condition():
        time.sleep(0.05)
    return condition()


def test_run_finishes_and_saves_after_browser_disconnects(monkeypatch):
    saved, outcome = _background_setup(monkeypatch)
    with TestClient(main.app) as tc:                       # one server loop for the whole test
        with tc.websocket_connect("/ws/research") as ws:
            ws.send_json({"type": "start", "token": "good", "query": "q"})
            assert ws.receive_json()["agent"] == "run"
        # socket closed without cancelling
        assert _wait_for(lambda: outcome == ["finished"])
        assert _wait_for(lambda: any(u.get("report") == "# Finished in the background" for u in saved))
        assert _wait_for(lambda: not main.BACKGROUND_RUNS)          # task released when done


def test_explicit_cancel_still_stops_the_run(monkeypatch):
    saved, outcome = _background_setup(monkeypatch)
    with TestClient(main.app) as tc:
        with tc.websocket_connect("/ws/research") as ws:
            ws.send_json({"type": "start", "token": "good", "query": "q"})
            assert ws.receive_json()["agent"] == "run"
            ws.send_json({"type": "cancel"})
            msgs = [ws.receive_json() for _ in range(2)]
        assert any(m.get("status") == "cancelled" for m in msgs)
        assert _wait_for(lambda: outcome == ["cancelled"])
        assert not any(u.get("report") for u in saved)


def test_archive_and_delete_reports(client, monkeypatch):
    calls = []
    monkeypatch.setattr(sc, "set_archived", lambda t, tok, a=True: calls.append(("archive", t, tok, a)) or True)
    monkeypatch.setattr(sc, "delete_research", lambda t, tok: calls.append(("delete", t, tok)) or True)

    assert client.post(f"/api/research/{TASK}/archive", json={"archived": True}).status_code in (401, 403)
    assert client.post(f"/api/research/{TASK}/archive", headers=AUTH, json={"archived": True}).json() == {"archived": True}
    assert client.post(f"/api/research/{TASK}/archive", headers=AUTH, json={"archived": False}).json() == {"archived": False}
    assert client.delete(f"/api/research/{TASK}").status_code in (401, 403)
    assert client.delete(f"/api/research/{TASK}", headers=AUTH).json() == {"deleted": TASK}
    assert calls == [("archive", TASK, "good", True), ("archive", TASK, "good", False), ("delete", TASK, "good")]


def test_archive_and_delete_reject_bad_ids_and_other_users(client, monkeypatch):
    monkeypatch.setattr(sc, "set_archived", lambda *a, **k: False)    # RLS: not this user's
    monkeypatch.setattr(sc, "delete_research", lambda *a, **k: False)
    assert client.post(f"/api/research/{TASK}/archive", headers=AUTH, json={}).status_code == 404
    assert client.delete(f"/api/research/{TASK}", headers=AUTH).status_code == 404
    assert client.delete("/api/research/not-a-uuid", headers=AUTH).status_code == 404
