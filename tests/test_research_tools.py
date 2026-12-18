import asyncio

import backend.tools.parallel_search as ps
from backend.agents.planner_agent import ResearchPlan, SubTask
from backend.tools.research_tools import best_passage


def test_best_passage_picks_the_window_matching_the_query():
    text = ("Intro about the company history and its founders. " * 20
            + "UPI processed 16 billion transactions in March 2024. " + "Unrelated closing text. " * 20)
    passage = best_passage(text, "UPI transactions 2024", size=120)
    assert passage.startswith("UPI processed 16 billion transactions")


def test_short_text_is_returned_whole():
    assert best_passage("  short   text ", "anything") == "short text"


def test_a_failing_tool_does_not_stop_the_search(monkeypatch):
    def web(query):
        return "tavily", [{"title": f"Web {query}", "url": f"https://web.example/{query}", "content": "c"}]

    def broken(query):
        raise RuntimeError("403 robot policy")

    monkeypatch.setattr(ps, "search_web", web)
    monkeypatch.setattr(ps, "search_wikipedia", broken)
    monkeypatch.setattr(ps, "read_page", lambda url: None)
    plan = ResearchPlan(sub_tasks=[SubTask(title="A", description="d", search_queries=["q1"],
                                           tools=["wikipedia"])])
    _, sources, failed = asyncio.run(ps.fan_out_search(plan))
    assert failed == 1
    assert [s["tool"] for s in sources] == ["web"]


def test_page_text_replaces_the_snippet(monkeypatch):
    monkeypatch.setattr(ps, "search_web", lambda q: ("tavily", [
        {"title": "T", "url": "https://web.example/a", "content": "menu home login"}]))
    page = "Navigation. " * 30 + "Retrieval grounding cut hallucinations in the study. " + "Footer. " * 30
    monkeypatch.setattr(ps, "read_page", lambda url: page)
    plan = ResearchPlan(sub_tasks=[SubTask(title="A", description="d",
                                           search_queries=["retrieval grounding hallucinations"])])
    _, sources, _ = asyncio.run(ps.fan_out_search(plan))
    assert "Retrieval grounding cut hallucinations" in sources[0]["content"]
