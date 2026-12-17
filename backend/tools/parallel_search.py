"""Fan-out retrieval: run every planned search query at the same time.

The old Search step was an agent loop: the LLM picked one query, read the
results, picked the next, and resent the whole growing conversation each turn.
Under an 8k tokens-per-minute limit that took minutes. The Planner already
writes the queries, so code can run them in parallel with no LLM in the loop.
"""

import asyncio
import logging

from backend.tools.web_search import SearchUnavailableError, search_web

logger = logging.getLogger(__name__)

QUERIES_PER_SUBTASK = 2
MAX_QUERIES = 8
# The analyzer reads every source in one prompt, which must fit Groq's free
# 8k tokens-per-minute budget alongside its answer.
MAX_SOURCES = 20
EXCERPT_CHARS = 450


async def fan_out_search(plan) -> tuple[str, list[dict], int]:
    """Search every query in the plan concurrently.

    Returns (sources_text, sources, failed_query_count). Sources are de-duplicated
    by URL and numbered [1], [2], ... so later agents can cite them.
    """
    jobs = []  # (sub_task_title, query)
    for sub_task in plan.sub_tasks:
        for query in sub_task.search_queries[:QUERIES_PER_SUBTASK]:
            jobs.append((sub_task.title, query))
    jobs = jobs[:MAX_QUERIES]

    async def run(query):
        try:
            return await asyncio.to_thread(search_web, query)
        except SearchUnavailableError as e:
            logger.warning("Search failed for %r: %s", query, e)
            return None

    outcomes = await asyncio.gather(*(run(q) for _, q in jobs))

    seen = set()
    sources = []
    failed = 0
    for (title, query), outcome in zip(jobs, outcomes):
        if outcome is None:
            failed += 1
            continue
        _provider, results = outcome
        for r in results:
            url = r.get("url", "")
            if not url or url in seen:
                continue
            seen.add(url)
            sources.append({
                "id": len(sources) + 1,
                "sub_task": title,
                "query": query,
                "title": r.get("title", "").strip(),
                "url": url,
                "content": r.get("content", "")[:EXCERPT_CHARS].strip(),
            })

    sources = _balanced_top(sources, MAX_SOURCES)

    if not sources:
        raise SearchUnavailableError(f"No sources found for any of the {len(jobs)} planned queries.")

    return format_sources(sources), sources, failed


def format_sources(sources: list[dict]) -> str:
    lines = []
    current = None
    for s in sources:
        if s["sub_task"] != current:
            current = s["sub_task"]
            lines.append(f"\n## {current}")
        lines.append(f"[{s['id']}] {s['title']}\nURL: {s['url']}\n{s['content']}")
    return "\n\n".join(lines).strip()


def _balanced_top(sources: list[dict], limit: int) -> list[dict]:
    """Keep up to `limit` sources, taking them round-robin across sub-tasks so
    every sub-question stays covered, then renumber them [1]..[n]."""
    by_task: dict[str, list[dict]] = {}
    for s in sources:
        by_task.setdefault(s["sub_task"], []).append(s)
    picked = []
    while len(picked) < limit and any(by_task.values()):
        for task in list(by_task):
            if by_task[task] and len(picked) < limit:
                picked.append(by_task[task].pop(0))
    picked.sort(key=lambda s: s["id"])
    for i, s in enumerate(picked, 1):
        s["id"] = i
    return picked


async def follow_up_search(queries: list[str], existing: list[dict], limit: int = 8) -> list[dict]:
    """Search the critic's follow-up queries in parallel and return only new
    sources, numbered after the existing ones so earlier citations stay valid."""
    async def run(query):
        try:
            return await asyncio.to_thread(search_web, query)
        except SearchUnavailableError as e:
            logger.warning("Follow-up search failed for %r: %s", query, e)
            return None

    outcomes = await asyncio.gather(*(run(q) for q in queries))
    seen = {s["url"] for s in existing}
    next_id = max((s["id"] for s in existing), default=0) + 1
    new = []
    # Round-robin across queries so every flagged claim gets a chance.
    pools = [list(o[1]) if o else [] for o in outcomes]
    while len(new) < limit and any(pools):
        for query, pool in zip(queries, pools):
            while pool and len(new) < limit:
                r = pool.pop(0)
                url = r.get("url", "")
                if url and url not in seen:
                    seen.add(url)
                    new.append({
                        "id": next_id + len(new), "sub_task": "Follow-up", "query": query,
                        "title": r.get("title", "").strip(), "url": url,
                        "content": r.get("content", "")[:EXCERPT_CHARS].strip(),
                    })
                    break
    return new
