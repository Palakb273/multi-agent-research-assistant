import json
import asyncio
import re
import threading
import time

from crewai import Crew, Process
from crewai.hooks.llm_hooks import register_before_llm_call_hook

from backend.config import get_llm, GROQ_MODEL_FAST


class RunCancelled(Exception):
    """Raised inside an agent's thread when the user cancels the run."""


class RateLimitExhausted(Exception):
    """The provider's quota is used up for longer than is worth waiting."""


# A per-minute limit resets quickly, so short waits are retried here. A daily
# limit can mean a wait of many minutes: fail fast with a clear message instead.
MAX_WAIT_SECONDS = 150  # per-minute waits seen up to ~2 min; daily limits take far longer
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
                print(f"⚠️ {agent.role}: falling back to {GROQ_MODEL_FAST} (rate limited)")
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


async def run_research(query, progress_callback=None, cancel_event: threading.Event | None = None,
                       review_plan=None, doc_chunks=None, template=None):
    """Run the research graph (see graph.py) and return its results.

    `cancel_event` lets the caller stop the run: a before-LLM-call hook blocks
    every model call once it is set, so a cancelled run stops spending tokens
    instead of finishing quietly in a background thread.
    """
    from backend.graph import run_graph   # graph.py imports this module

    cancel_event = cancel_event or threading.Event()

    async def notify(agent_name, status, data=None):
        if progress_callback:
            await progress_callback(agent_name, status, data)

    try:
        state = await run_graph(query, notify, cancel_event, review_plan, doc_chunks, template)
    except asyncio.CancelledError:
        # The awaiting coroutine was cancelled; tell the worker thread to stop too.
        cancel_event.set()
        raise

    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    usage.update(state.get("token_usage") or {})
    return {
        "plan": state["plan"],
        "sub_tasks": json.dumps(state["plan"], indent=2),
        "sources": state["sources_text"],
        "source_list": state["sources"],
        "analysis": state["analysis"],
        "chart_data": state.get("chart_data"),
        "chart_title": state.get("chart_title"),
        "report": state["report"],
        "citation_check": state["citation_check"],
        "safety": state.get("safety", {}),
        "critic": {
            "revisions": state.get("revisions", 0),
            "unsupported_before": state.get("unsupported_before", 0),
            "unsupported_after": state["citation_check"]["unsupported"],
        },
        "token_usage": usage,
        "usage_by_node": state.get("usage_by_node") or {},
        "trace": state.get("trace") or [],
    }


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
