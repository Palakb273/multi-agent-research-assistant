"""Shared test setup.

The tests never call a real LLM, search engine or database. Agent steps are
replaced with a fake that returns scripted answers, so every run is fast,
free and deterministic, and CI needs no API keys.
"""
import os

# Dummy settings so modules import without a .env file (e.g. in CI).
for key, value in {
    "GROQ_API_KEY": "test-key",
    "SUPABASE_URL": "https://example.supabase.co",
    "SUPABASE_KEY": "test-key",
    "TAVILY_API_KEY": "test-key",
}.items():
    os.environ.setdefault(key, value)

import pytest  # noqa: E402

from backend.agents.planner_agent import ResearchPlan, SubTask  # noqa: E402
from backend.agents.analyzer_agent import ChartData  # noqa: E402


class FakeOutput:
    """Stands in for a CrewAI output: str() gives the text, .pydantic the model."""

    def __init__(self, raw="", pydantic=None, tokens=100):
        self.raw, self.pydantic = raw, pydantic
        self.token_usage = type("U", (), {"prompt_tokens": tokens, "completion_tokens": 0,
                                          "total_tokens": tokens})()

    def __str__(self):
        return self.raw


SOURCES = [
    {"id": i, "sub_task": "A", "query": "q", "title": f"Source {i}",
     "url": f"https://s{i}.example", "content": f"fact {i}"}
    for i in (1, 2, 3)
]
DRAFT = "# Report\n\nAlpha is true [1]. Beta is true [2]. Gamma is true [3]. Delta is true [1].\n"


class FakeLLM:
    """Scripted answers for each agent, keyed by the agent's role.

    unsupported: sentence prefixes the fake verifier rejects.
    fail_revision: the revision step raises, as if the quota ran out.
    """

    def __init__(self, unsupported=("Beta is", "Delta"), fail_revision=False):
        self.unsupported = unsupported
        self.fail_revision = fail_revision
        self.calls = []

    def __call__(self, agent, task, cancel_event):
        role = agent.role
        self.calls.append(role)
        if "Planner" in role:
            return FakeOutput(pydantic=ResearchPlan(sub_tasks=[
                SubTask(title="A", description="d", search_queries=["q"])]))
        if "Analyst" in role:
            if task.output_pydantic is ChartData:
                return FakeOutput(pydantic=ChartData(chart_title="t", chart_data=[
                    {"label": "a", "value": 1}, {"label": "b", "value": 2}]))
            return FakeOutput("analysis text")
        if "Writer" in role:
            if "fact-checker" in task.description:
                if self.fail_revision:
                    from backend.crew import RateLimitExhausted
                    raise RateLimitExhausted("quota used up")
                return FakeOutput("1: Beta per new data [4].\n2: Delta is softened.")
            return FakeOutput(DRAFT)
        if "Verifier" in role:
            lines = []
            for line in task.description.splitlines():
                head, _, text = line.partition(". ")
                if head.isdigit() and text:
                    ok = not text.startswith(tuple(self.unsupported))
                    lines.append(f"{head}: {'yes' if ok else 'no'}")
            return FakeOutput("\n".join(lines))
        if "Critic" in role:
            return FakeOutput("- beta evidence\n- delta evidence")
        raise AssertionError(f"unexpected agent {role}")


@pytest.fixture
def fake_pipeline(monkeypatch):
    """Patch the graph's LLM step and searches; returns a function to install a FakeLLM."""
    import backend.graph as graph

    async def fake_fan_out(plan):
        return "sources text", [dict(s) for s in SOURCES], 0

    async def fake_follow_up(queries, existing):
        return [{"id": 4, "sub_task": "Follow-up", "query": queries[0], "title": "Source 4",
                 "url": "https://s4.example", "content": "beta evidence"}]

    monkeypatch.setattr(graph, "fan_out_search", fake_fan_out)
    monkeypatch.setattr(graph, "follow_up_search", fake_follow_up)

    def install(**kwargs):
        llm = FakeLLM(**kwargs)
        monkeypatch.setattr(graph, "_run_step", llm)
        return llm

    return install
