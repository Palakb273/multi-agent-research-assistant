"""Critic agent: reviews the verifier's findings and plans targeted re-research.

The verifier says *which* cited sentences their sources don't support. The
critic decides *what to search for* so the writer can either back those
claims with real evidence or drop them. This is the reflection step that
makes the pipeline self-correcting instead of a fixed one-way sequence.
"""

import re

from crewai import Agent, Task

from backend.config import get_llm

MAX_FOLLOW_UP_QUERIES = 4
QUERY_LINE = re.compile(r"^\s*(?:[-*]|\d+[.)])\s*(.+?)\s*$", re.M)


def create_critic_agent():
    return Agent(
        role="Research Critic",
        goal="Find evidence gaps in a draft report and plan searches that close them.",
        backstory=("You review research drafts the way a demanding editor does: every "
                   "factual claim needs a source that actually says it."),
        llm=get_llm("analyzer"),
        max_iter=2,
        verbose=True,
    )


def create_critic_task(agent, research_query: str, unsupported: list[dict]):
    listed = "\n".join(f"- {c['text']}" for c in unsupported)
    return Task(
        description=(
            f"Research question: {research_query}\n\n"
            f"These sentences in the draft are not supported by the sources they cite:\n"
            f"{listed}\n\n"
            f"Write up to {MAX_FOLLOW_UP_QUERIES} concise web search queries that would find "
            f"authoritative evidence for (or against) these claims. Group related claims "
            f"into one query. Answer with one query per line, each starting with '- '."
        ),
        expected_output=f"Up to {MAX_FOLLOW_UP_QUERIES} lines, each '- <search query>'.",
        agent=agent,
    )


def parse_queries(text: str) -> list[str]:
    queries = [q.strip('"\' ') for q in QUERY_LINE.findall(text)]
    return [q for q in queries if len(q) > 3][:MAX_FOLLOW_UP_QUERIES]
