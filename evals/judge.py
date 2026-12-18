"""LLM-as-judge: which expected key facts does a report cover?

Faithfulness (are cited claims supported by their sources?) is measured by the
pipeline's own citation verifier. This judge measures coverage, the other half
of quality: an answer can be fully faithful and still miss the main points.
The judge answers one line per fact ("2: yes"), parsed with a regex, which is
cheaper and more reliable for small models than JSON.
"""

import re

from crewai import Agent, Task

from backend.config import get_llm

VERDICT = re.compile(r"^\s*(\d+)\s*[:.)-]\s*(yes|no)\b", re.I | re.M)
REPORT_CHARS = 12000      # keeps the judge prompt inside the free tier's per-minute budget


def create_judge(agent_llm=None):
    return Agent(
        role="Research Report Judge",
        goal="Decide which expected facts a research report covers.",
        backstory="You grade research reports fairly: a fact counts as covered if the report "
                  "states it or something equivalent in meaning, even in different words.",
        llm=agent_llm or get_llm("critic"),
        max_iter=2,
        verbose=False,
    )


def create_judge_task(agent, report: str, facts: list[str]):
    listed = "\n".join(f"{i}. {f}" for i, f in enumerate(facts, 1))
    return Task(
        description=(
            f"Report:\n<report>\n{report[:REPORT_CHARS]}\n</report>\n\n"
            f"Expected facts:\n{listed}\n\n"
            f"For each expected fact, does the report state it or an equivalent? "
            f"Answer with one line per fact and nothing else:\n1: yes\n2: no"
        ),
        expected_output="One line per fact number: '<number>: yes' or '<number>: no'.",
        agent=agent,
    )


def parse_coverage(text: str, n_facts: int) -> dict[int, bool]:
    return {int(n): a.lower() == "yes" for n, a in VERDICT.findall(text) if 1 <= int(n) <= n_facts}
