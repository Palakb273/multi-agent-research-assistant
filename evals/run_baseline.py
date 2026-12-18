"""Benchmark the research pipeline on a fixed question set.

Records, per question: latency of each agent and in total, token usage,
how many distinct source URLs were found, report length, and errors.
These are the "before" numbers that later upgrades are compared against.

Usage:
    python -m evals.run_baseline                 # all questions
    python -m evals.run_baseline --limit 3       # quick smoke run
    python -m evals.run_baseline --out evals/results/after_langgraph.json
"""

import argparse
import asyncio
import json
import re
import statistics
import time
from datetime import datetime
from pathlib import Path

from backend.crew import run_research

URL_RE = re.compile(r"https?://[^\s)\]|>\"']+")
QUESTIONS = Path(__file__).parent / "questions.json"


async def run_one(question: dict) -> dict:
    stage_started = {}
    stage_seconds = {}

    async def on_progress(agent, status, data=None):
        now = time.perf_counter()
        if status == "active":
            stage_started[agent] = now
        elif status == "done" and agent in stage_started:
            stage_seconds[agent] = round(now - stage_started[agent], 2)

    started = time.perf_counter()
    row = {"id": question["id"], "query": question["query"]}
    try:
        result = await run_research(question["query"], on_progress)
        urls = set(URL_RE.findall(result.get("sources", "")))
        row.update(
            ok=True,
            stage_seconds=stage_seconds,
            source_urls=len(urls),
            report_words=len(result.get("report", "").split()),
            has_chart_data=bool(result.get("chart_data")),
            token_usage=result.get("token_usage"),
            citation_check=result.get("citation_check"),
            critic=result.get("critic"),
            usage_by_node=result.get("usage_by_node"),
            report=result.get("report", ""),
        )
        if question.get("key_facts"):
            row["key_fact_coverage"] = await judge_coverage(row["report"], question["key_facts"])
    except Exception as e:
        row.update(ok=False, error=f"{type(e).__name__}: {e}", stage_seconds=stage_seconds)
    row["total_seconds"] = round(time.perf_counter() - started, 2)
    return row


async def judge_coverage(report: str, facts: list[str]) -> dict:
    """Ask the judge which key facts the report covers. A judge failure is
    recorded, not fatal: the run itself succeeded."""
    import threading
    from backend.crew import _run_step
    from evals.judge import create_judge, create_judge_task, parse_coverage
    try:
        judge = create_judge()
        out = await asyncio.to_thread(_run_step, judge, create_judge_task(judge, report, facts),
                                      threading.Event())
        verdicts = parse_coverage(str(out), len(facts))
        return {"covered": sum(verdicts.values()), "judged": len(verdicts), "facts": len(facts)}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"[:200]}


def _coverage(runs):
    judged = [r["key_fact_coverage"] for r in runs if (r.get("key_fact_coverage") or {}).get("judged")]
    covered = sum(c["covered"] for c in judged)
    total = sum(c["judged"] for c in judged)
    return round(covered / total, 2) if total else None


def _avg_by_node(runs):
    nodes = {n for r in runs for n in (r.get("usage_by_node") or {})}
    return {n: round(statistics.mean((r.get("usage_by_node") or {}).get(n, {}).get("total_tokens", 0)
                                     for r in runs)) for n in sorted(nodes)}


def _citation_precision(runs):
    checked = [r["citation_check"] for r in runs if r.get("citation_check")]
    sup = sum(c["supported"] for c in checked)
    total = sup + sum(c["unsupported"] for c in checked)
    return round(sup / total, 2) if total else None


def summarise(rows: list[dict]) -> dict:
    ok = [r for r in rows if r["ok"]]
    if not ok:
        return {"runs": len(rows), "succeeded": 0, "success_rate": 0.0}
    latencies = sorted(r["total_seconds"] for r in ok)
    p95_index = max(0, round(0.95 * len(latencies)) - 1)
    return {
        "runs": len(rows),
        "succeeded": len(ok),
        "success_rate": round(len(ok) / len(rows), 2),
        "latency_p50_s": round(statistics.median(latencies), 1),
        "latency_p95_s": round(latencies[p95_index], 1),
        "avg_total_tokens": round(statistics.mean(r["token_usage"]["total_tokens"] for r in ok)),
        "avg_source_urls": round(statistics.mean(r["source_urls"] for r in ok), 1),
        "runs_with_zero_sources": sum(1 for r in ok if r["source_urls"] == 0),
        "avg_report_words": round(statistics.mean(r["report_words"] for r in ok)),
        "chart_data_rate": round(sum(r["has_chart_data"] for r in ok) / len(ok), 2),
        # Share of cited sentences the verifier found supported by their source.
        "citation_precision": _citation_precision(ok),
        # Share of expected key facts the reports cover, graded by an LLM judge.
        "key_fact_coverage": _coverage(ok),
        "avg_tokens_by_node": _avg_by_node(ok),
    }


def check_gate(summary: dict) -> list[str]:
    """Compare a summary against evals/thresholds.json; return the failures."""
    thresholds = json.loads((Path(__file__).parent / "thresholds.json").read_text(encoding="utf-8"))
    failures = []
    for metric, minimum in thresholds.items():
        value = summary.get(metric)
        if value is None or value < minimum:
            failures.append(f"{metric} = {value}, minimum {minimum}")
    return failures


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--out", default="evals/results/baseline.json")
    parser.add_argument("--gate", action="store_true",
                        help="exit with an error if quality is below evals/thresholds.json")
    parser.add_argument("--pause", type=float, default=20.0,
                        help="seconds between questions, to stay under free-tier rate limits")
    args = parser.parse_args()

    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))[: args.limit]
    rows = []
    for i, q in enumerate(questions, 1):
        print(f"[{i}/{len(questions)}] {q['query']}")
        row = await run_one(q)
        rows.append(row)
        status = "ok" if row["ok"] else "FAILED " + row["error"][:120]
        print(f"    {status} in {row['total_seconds']}s")
        if i < len(questions):
            await asyncio.sleep(args.pause)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    ran_at = datetime.now().isoformat(timespec="seconds")
    # Save the runs first: a bug in the summary must never lose a benchmark
    # that took many minutes and a good part of the daily quota.
    out.write_text(json.dumps({"ran_at": ran_at, "runs": rows}, indent=2), encoding="utf-8")
    summary = summarise(rows)
    out.write_text(json.dumps({"ran_at": ran_at, "summary": summary, "runs": rows}, indent=2),
                   encoding="utf-8")
    print("\nSummary:", json.dumps(summary, indent=2))
    print(f"Saved to {out}")
    if args.gate:
        failures = check_gate(summary)
        for f in failures:
            print("GATE FAILED:", f)
        if failures:
            raise SystemExit(1)
        print("Quality gate passed.")


if __name__ == "__main__":
    asyncio.run(main())
