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


def test_review_pauses_and_search_uses_the_edited_plan(fake_pipeline, monkeypatch):
    fake_pipeline(unsupported=())
    searched = []

    async def recording_fan_out(plan):
        searched.append([q for t in plan.sub_tasks for q in t.search_queries])
        from tests.conftest import SOURCES
        return "sources text", [dict(s) for s in SOURCES], 0

    monkeypatch.setattr(graph, "fan_out_search", recording_fan_out)
    shown = []

    async def reviewer(plan):
        shown.append(plan)
        plan["sub_tasks"][0]["search_queries"] = ["my edited query"]
        return {"plan": plan}

    result = asyncio.run(crew.run_research("q", review_plan=reviewer))
    assert len(shown) == 1                             # paused exactly once, after planning
    assert searched == [["my edited query"]]          # the run resumed with the user's plan
    assert result["plan"]["sub_tasks"][0]["search_queries"] == ["my edited query"]


def test_approving_without_edits_keeps_the_plan(fake_pipeline):
    fake_pipeline(unsupported=())

    async def approve(plan):
        return {}

    result = asyncio.run(crew.run_research("q", review_plan=approve))
    assert result["plan"]["sub_tasks"][0]["search_queries"] == ["q"]


def test_invalid_edited_plan_is_rejected(fake_pipeline):
    fake_pipeline(unsupported=())

    async def bad(plan):
        return {"plan": {"sub_tasks": []}}             # fails ResearchPlan validation

    with pytest.raises(Exception):
        asyncio.run(crew.run_research("q", review_plan=bad))


def test_trace_has_a_span_per_node_run(fake_pipeline):
    fake_pipeline()                       # critic path: verify runs twice
    result = run()
    nodes = [s["node"] for s in result["trace"]]
    assert nodes[:5] == ["plan", "review", "search", "analyze", "write"]
    assert nodes.count("verify") == 2 and nodes[-1] == "finalize"
    assert all(s["duration_s"] >= 0 and s["start_s"] >= 0 for s in result["trace"])
    assert sum(s["tokens"] for s in result["trace"]) == result["token_usage"]["total_tokens"]


def test_template_shapes_planner_and_writer_prompts(fake_pipeline, monkeypatch):
    import backend.graph as graph
    llm = fake_pipeline(unsupported=())
    prompts = {}

    def recording(agent, task, event):
        prompts.setdefault(agent.role, task.description)
        return llm(agent, task, event)

    monkeypatch.setattr(graph, "_run_step", recording)
    asyncio.run(crew.run_research("EU AI Act", template="policy"))
    planner = next(v for k, v in prompts.items() if "Plan" in k)
    writer = next(v for k, v in prompts.items() if "Writ" in k)
    assert "who it affects" in planner
    assert "- Key Provisions" in writer and "- Recommendations" in writer


def test_unknown_template_falls_back_to_general():
    from backend.templates import get_template
    assert get_template("nope")["name"] == "General research"
    assert get_template(None)["name"] == "General research"
