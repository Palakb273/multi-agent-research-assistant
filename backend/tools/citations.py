"""Grounded citations: check that every [n] in a report points at a real source
that actually supports the sentence, and build the References list in code.

Why code builds References: if the model writes them, it can invent titles and
URLs. Here every reference comes from the search results, so every link is real.

Flow:
    1. extract_claims()  - find each sentence that cites [n]
    2. verifier LLM      - one small batched call: is each claim supported by
                           the excerpt(s) it cites? (see create_verify_task)
    3. apply_verdicts()  - drop citations to sources that don't exist, mark
                           unsupported ones, append real References
"""

import re

from crewai import Agent, Task

from backend.config import get_llm
from backend.tools.safety import UNTRUSTED_NOTE, wrap_source

CITATION = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
# A model's own References / Sources section, which we replace with ours.
OWN_REFERENCES = re.compile(r"\n#+\s*(References|Sources|Bibliography)\b.*\Z", re.I | re.S)
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'(*])")

MAX_CLAIMS = 40
VERIFY_BATCH = 8      # claims per verifier call; keeps prompts small and answers complete
CLAIM_CHARS = 300
EXCERPT_CHARS = 450  # everything parallel_search keeps per source


def strip_own_references(report: str) -> str:
    return OWN_REFERENCES.sub("", report).rstrip()


def cited_ids(text: str) -> list[int]:
    return [int(n) for group in CITATION.findall(text) for n in re.split(r"\s*,\s*", group)]


def extract_claims(report: str) -> list[dict]:
    """Every sentence that carries at least one [n], with the ids it cites."""
    claims = []
    for line in report.splitlines():
        if line.lstrip().startswith("#"):
            continue
        for sentence in SENTENCE_END.split(line):
            ids = cited_ids(sentence)
            if ids:
                text = re.sub(r"\s+([.,;:])", r"\1", CITATION.sub("", sentence)).strip(" -*>")
                claims.append({"id": len(claims) + 1, "text": text[:CLAIM_CHARS], "sources": ids,
                               "raw": sentence})
    return claims


# ----- verifier -------------------------------------------------------------

VERDICT_LINE = re.compile(r"^\s*(\d+)\s*[:.)-]\s*(yes|no)\b", re.I | re.M)


def parse_verdicts(text: str) -> dict[int, bool]:
    """Read lines like '3: yes' / '4: no'. Plain text instead of JSON because
    the small model often produced JSON that failed schema validation."""
    return {int(n): ans.lower() == "yes" for n, ans in VERDICT_LINE.findall(text)}


def create_verifier_agent():
    return Agent(
        role="Citation Verifier",
        goal="Check whether each claim is supported by the source excerpts it cites.",
        backstory=("You are a strict fact-checker. A claim is supported only if the cited "
                   "excerpt states it or clearly implies it. General knowledge does not count."),
        llm=get_llm("verifier"),
        max_iter=2,
        verbose=True,
    )


def create_verify_task(agent, claims: list[dict], sources: dict[int, dict]):
    used = sorted({i for c in claims for i in c["sources"] if i in sources})
    excerpts = "\n\n".join(wrap_source(i, sources[i]["title"], sources[i]["content"][:EXCERPT_CHARS])
                           for i in used)
    listed = "\n".join(f"{c['id']}. {c['text']} (cites {', '.join(map(str, c['sources']))})"
                       for c in claims)
    return Task(
        description=(
            f"{UNTRUSTED_NOTE}\n\nSource excerpts:\n{excerpts}\n\n"
            f"Claims:\n{listed}\n\n"
            f"For every claim, decide whether the excerpt(s) it cites support it. "
            f"Answer with one line per claim and nothing else, in the form:\n"
            f"1: yes\n2: no"
        ),
        expected_output="One line per claim number: '<number>: yes' or '<number>: no'.",
        agent=agent,
    )


# ----- apply ------------------------------------------------------------------

def apply_verdicts(report: str, claims: list[dict], verdicts: dict[int, bool] | None,
                   sources: list[dict]) -> tuple[str, dict]:
    """Rewrite citations as links and append real References.

    verdicts maps claim id -> supported. None means verification didn't run;
    citations are then linked but counted as unchecked.
    """
    by_id = {s["id"]: s for s in sources}
    stats = {"claims": len(claims), "supported": 0, "unsupported": 0,
             "invalid": 0, "unchecked": 0}

    def link(n: int, ok: bool | None) -> str:
        # Each citation links to its source. The link title tells the frontend
        # how to style it (the hover text explains it to the reader).
        title = {True: "Checked against source", False: "Not supported by this source",
                 None: "Not checked"}[ok]
        return f'[[{n}]]({by_id[n]["url"]} "{title}")'

    for c in claims:
        ok = verdicts.get(c["id"]) if verdicts is not None else None
        if ok is None:
            stats["unchecked"] += 1
        else:
            stats["supported" if ok else "unsupported"] += 1

        def replace(match, ok=ok):
            ids = [int(n) for n in re.split(r"\s*,\s*", match.group(1))]
            real = [n for n in ids if n in by_id]
            stats["invalid"] += len(ids) - len(real)
            return "".join(link(n, ok) for n in real)

        report = report.replace(c["raw"], CITATION.sub(replace, c["raw"]), 1)

    used = sorted({n for c in claims for n in c["sources"] if n in by_id})
    if used:
        refs = "\n".join(f'- [{n}] [{by_id[n]["title"] or by_id[n]["url"]}]({by_id[n]["url"]})'
                         for n in used)
        report += "\n\n## References\n\n" + refs
    return report, stats
