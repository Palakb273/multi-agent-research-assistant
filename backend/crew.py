import json
import asyncio
import re
import threading
import time

from crewai import Crew, Process
from crewai.hooks.llm_hooks import register_before_llm_call_hook

from backend.config import get_llm, GROQ_MODEL_FAST

from backend.agents.planner_agent import create_planner_agent, create_planner_task
from backend.tools.parallel_search import fan_out_search
from backend.tools.citations import (
    MAX_CLAIMS, VERIFY_BATCH, apply_verdicts, create_verifier_agent, create_verify_task,
    extract_claims, parse_verdicts, strip_own_references,
)
from backend.agents.analyzer_agent import create_analyzer_agent, create_analyzer_task, create_chart_task
from backend.agents.writer_agent import create_writer_agent, create_writer_task


class RunCancelled(Exception):
    """Raised inside an agent's thread when the user cancels the run."""


class RateLimitExhausted(Exception):
    """The provider's quota is used up for longer than is worth waiting."""


# A per-minute limit resets quickly, so short waits are retried here. A daily
# limit can mean a wait of many minutes: fail fast with a clear message instead.
MAX_WAIT_SECONDS = 90  # per-minute limits clear within 60s; daily limits take far longer
MAX_RATE_LIMIT_RETRIES = 3
_RETRY_IN = re.compile(r"try again in (?:(\d+)m)?([\d.]+)s", re.IGNORECASE)


def _rate_limit_wait(error: Exception):
    """Seconds the provider asks us to wait, or None if this isn't a rate limit."""
    text = str(error)
    if "rate_limit" not in text and "429" not in text:
        return None
    match = _RETRY_IN.search(text)
    if not match:
        return MAX_WAIT_SECONDS
    minutes = int(match.group(1) or 0)
    return minutes * 60 + float(match.group(2))


# Which run's cancel flag each live agent belongs to. One global hook checks it
# before every LLM request, so a cancelled run makes no further model calls.
_cancel_by_agent: dict[int, threading.Event] = {}


def _block_cancelled_runs(context):
    # CrewAI swallows exceptions raised in hooks; returning False is its way to
    # block a call, which makes kickoff() raise LLMCallBlockedError.
    event = _cancel_by_agent.get(id(context.agent))
    if event is not None and event.is_set():
        return False
    return None


register_before_llm_call_hook(_block_cancelled_runs)


def _run_step(agent, task, cancel_event: threading.Event):
    """Run one agent to completion in the current (worker) thread."""
    _cancel_by_agent[id(agent)] = cancel_event
    try:
        return _kickoff_with_retries(agent, task, cancel_event)
    finally:
        _cancel_by_agent.pop(id(agent), None)


def _kickoff_with_retries(agent, task, cancel_event: threading.Event):
    crew = Crew(agents=[agent], tasks=[task], process=Process.sequential, verbose=True)

    for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
        if cancel_event.is_set():
            raise RunCancelled()
        try:
            return crew.kickoff()
        except RunCancelled:
            raise
        except Exception as e:
            if cancel_event.is_set():
                raise RunCancelled() from e
            wait = _rate_limit_wait(e)
            if wait is None:
                raise
            if wait > MAX_WAIT_SECONDS and not agent.llm.model.endswith(GROQ_MODEL_FAST):
                # This model's quota is gone for a while; each Groq model has its
                # own quota, so fall back to the smaller model and keep going.
                print(f"âš ï¸ {agent.role}: falling back to {GROQ_MODEL_FAST} (rate limited)")
                agent.llm = get_llm("planner")
                crew = Crew(agents=[agent], tasks=[task], process=Process.sequential, verbose=True)
                continue
            if wait > MAX_WAIT_SECONDS or attempt == MAX_RATE_LIMIT_RETRIES:
                minutes = max(1, round(wait / 60))
                raise RateLimitExhausted(
                    f"The free LLM quota is used up. Try again in about {minutes} min."
                ) from e
            # Sleep in small slices so a cancel is noticed quickly.
            deadline = time.monotonic() + wait + 1
            while time.monotonic() < deadline:
                if cancel_event.is_set():
                    raise RunCancelled()
                time.sleep(0.5)


async def run_research(query, progress_callback=None, cancel_event: threading.Event | None = None):
    """Run Planner -> Search -> Analyzer -> Writer.

    `cancel_event` lets the caller stop the run: agents check it after every
    step, so a cancelled run stops spending tokens instead of finishing quietly
    in a background thread.
    """
    cancel_event = cancel_event or threading.Event()

    async def notify(agent_name, status, data=None):
        if progress_callback:
            await progress_callback(agent_name, status, data)

    results = {"token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}

    def add_usage(crew_output):
        usage = getattr(crew_output, "token_usage", None)
        for key in results["token_usage"]:
            results["token_usage"][key] += getattr(usage, key, 0) or 0

    async def step(name, message, agent, task):
        await notify(name, "active", message)
        # CrewAI's kickoff() is blocking, so it runs in a worker thread to keep
        # the event loop free for other requests and runs.
        output = await asyncio.to_thread(_run_step, agent, task, cancel_event)
        add_usage(output)
        return output

    try:
        planner = create_planner_agent()
        plan_output = await step(
            "planner", "Breaking down your research question...",
            planner, create_planner_task(planner, query),
        )
        plan = plan_output.pydantic
        if plan is None:
            raise ValueError("The planner did not return a valid research plan.")
        results["plan"] = plan.model_dump()
        results["sub_tasks"] = plan.model_dump_json(indent=2)
        await notify("planner", "done", "\n".join(f"- {t.title}" for t in plan.sub_tasks))

        # Fan-out retrieval: every planned query runs at once, with no LLM in
        # the loop, so this step takes seconds and spends no model tokens.
        await notify("search", "active", "Searching all sub-questions in parallel...")
        if cancel_event.is_set():
            raise asyncio.CancelledError()
        results["sources"], sources, failed = await fan_out_search(plan)
        results["source_list"] = sources
        note = f"{len(sources)} unique sources from {len(plan.sub_tasks)} sub-questions"
        if failed:
            note += f" ({failed} queries failed)"
        await notify("search", "done", note)

        analyzer = create_analyzer_agent()
        results["analysis"] = str(await step(
            "analyzer", "Analyzing sources and extracting insights...",
            analyzer, create_analyzer_task(analyzer, results["sources"]),
        ))

        results["chart_data"] = None
        try:
            chart = (await step(
                "analyzer", "Extracting chart data...",
                analyzer, create_chart_task(analyzer, results["analysis"]),
            )).pydantic
            points = [p.model_dump() for p in chart.chart_data] if chart else []
            if len(points) >= 2:
                results["chart_data"] = points
                results["chart_title"] = chart.chart_title
                # Saved reports rebuild their chart from this block (see App.jsx).
                results["analysis"] += "\n\n## Visualization Data\n```json\n" + json.dumps(points) + "\n```"
        except (RunCancelled, asyncio.CancelledError):
            raise
        except Exception as e:
            # A chart is optional: never fail the whole report over it.
            print(f"âš ï¸ Chart extraction failed: {e}")
        await notify("analyzer", "done", results["analysis"])

        writer = create_writer_agent()
        # Titles alone made the writer guess which number fits a claim; a short
        # excerpt shows what each source actually says.
        source_index = "\n".join(f"[{x['id']}] {x['title']}: {x['content'][:220]}" for x in sources)
        draft = strip_own_references(str(await step(
            "writer", "Writing your research report...",
            writer, create_writer_task(writer, query, results["analysis"], source_index),
        )))

        # Grounded citations: check each cited sentence against its source.
        claims = extract_claims(draft)[:MAX_CLAIMS]
        verdicts = None
        if claims:
            await notify("writer", "active", f"Checking {len(claims)} citations against their sources...")
            try:
                # Batches keep each prompt small and each answer short: with 25
                # claims at once the model ran out of output room mid-list.
                by_id = {x["id"]: x for x in sources}
                verdicts = {}
                for i in range(0, len(claims), VERIFY_BATCH):
                    batch = claims[i:i + VERIFY_BATCH]
                    verifier = create_verifier_agent()
                    out = await step(
                        "writer", f"Checking citations {i + 1}-{i + len(batch)} of {len(claims)}...",
                        verifier, create_verify_task(verifier, batch, by_id),
                    )
                    verdicts.update(parse_verdicts(str(out)))
            except (RunCancelled, asyncio.CancelledError):
                raise
            except Exception as e:
                # Verification is a quality check: never lose the report over it.
                print(f"⚠️ Citation check failed: {e}")
        results["report"], results["citation_check"] = apply_verdicts(draft, claims, verdicts, sources)
        await notify("writer", "done", results["report"])

        return results

    except asyncio.CancelledError:
        # The awaiting coroutine was cancelled; tell the worker thread to stop too.
        cancel_event.set()
        raise


if __name__ == "__main__":
    async def test():
        async def print_progress(agent, status, data=None):
            print(f"[{agent.upper()}] {status}: {str(data)[:200] if data else ''}")

        result = await run_research(
            "What are the ethical implications of artificial intelligence?",
            progress_callback=print_progress,
        )
        print(result["report"])

    asyncio.run(test())
