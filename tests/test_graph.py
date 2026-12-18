"""The research graph end to end, with scripted agents (see conftest.FakeLLM)."""
import asyncio
import threading
import time

import pytest

import backend.crew as crew
import backend.graph as graph


def run(query="q"):
    return asyncio.run(crew.run_research(query))


def test_critic_revises_unsupported_claims(fake_pipeline):
    fake_pipeline()
    result = run()
    assert result["critic"] == {"revisions": 1, "unsupported_before": 2, "unsupported_after": 0}
    assert "https://s4.example" in result["report"]          # new source from the follow-up search
    assert "Delta is softened." in result["report"]
    assert "Alpha is true" in result["report"]                # untouched sentence kept


def test_clean_draft_skips_the_critic(fake_pipeline):
    llm = fake_pipeline(unsupported=())
    result = run()
    assert result["critic"]["revisions"] == 0
    assert not any("Critic" in role for role in llm.calls)


def test_failed_revision_keeps_the_verified_draft(fake_pipeline):
    fake_pipeline(fail_revision=True)
    result = run()
    assert result["critic"]["revisions"] == 0
    assert "Beta is true" in result["report"]                 # first draft kept, not lost
    assert result["citation_check"]["unsupported"] == 2


def test_results_include_chart_tokens_and_per_node_usage(fake_pipeline):
    fake_pipeline(unsupported=())
    result = run()
    assert result["chart_data"] == [{"label": "a", "value": 1.0}, {"label": "b", "value": 2.0}]
    assert result["token_usage"]["total_tokens"] > 0
    assert {"plan", "analyze", "write", "verify"} <= set(result["usage_by_node"])


def test_router_caps_the_critic_loop():
    bad = {"verdicts": {1: False, 2: False, 3: True}}
    assert graph.route_after_verify(bad) == "critic"
    assert graph.route_after_verify({**bad, "revision_attempts": graph.MAX_REVISIONS}) == "finalize"
    assert graph.route_after_verify({"verdicts": {1: False, 2: True, 3: True}}) == "finalize"


def test_cancel_stops_the_run(monkeypatch):
    started = []

    def slow_step(agent, task, event):
        started.append(agent.role)
        for _ in range(20):
            if event.is_set():
                raise crew.RunCancelled()
            time.sleep(0.05)
        raise AssertionError("cancel was not honoured")

    monkeypatch.setattr(graph, "_run_step", slow_step)

    async def scenario():
        event = threading.Event()
        task = asyncio.create_task(crew.run_research("q", None, event))
        await asyncio.sleep(0.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(1.2)
        return event

    event = asyncio.run(scenario())
    assert event.is_set()
    assert started == ["Senior Research Planner"]   # nothing started after the cancel
