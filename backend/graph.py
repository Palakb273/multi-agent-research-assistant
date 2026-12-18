"""graph.py - the research pipeline as a LangGraph state machine.

    plan -> search -> analyze -> write -> verify --(enough support)--> finalize
                                            ^  |
                                            |  +--(too many unsupported claims)--> critic
                                            |                                        |
                                            +-------------- revise <-----------------+

WHY a graph instead of a script:
  - The pipeline has a loop (verify -> critic -> revise -> verify). A graph makes
    the loop and its exit conditions explicit, in one place (the routers below).
  - Each node is a small function that reads the shared state and returns only
    the fields it changes. Nodes don't call each other, so each is easy to test.
  - The state is plain data, which is what checkpointing (resume a failed run)
    and human-in-the-loop (pause after planning) build on.

Runtime objects that can't live in state (the progress callback, the cancel
flag) travel in the run's config under "configurable".
"""

import asyncio
import json
import operator
import time
from typing import Annotated, Any, TypedDict

from langchain_core.runnables import RunnableConfig
import uuid

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from backend.agents.analyzer_agent import create_analyzer_agent, create_analyzer_task, create_chart_task
from backend.agents.critic_agent import create_critic_agent, create_critic_task, parse_queries
from backend.agents.planner_agent import create_planner_agent, create_planner_task
from backend.agents.writer_agent import apply_revisions, create_revision_task, create_writer_agent, create_writer_task
from backend.crew import RunCancelled, _run_step
from backend.tools.citations import (
    MAX_CLAIMS, VERIFY_BATCH, apply_verdicts, create_verifier_agent, create_verify_task,
    extract_claims, parse_verdicts, strip_own_references,
)
from backend.tools.parallel_search import fan_out_search, follow_up_search, format_sources
from backend.rag.retrieval import hybrid_search
from backend.tools.safety import clean_report, sanitize_source, wrap_source
from backend.templates import get_template


def _sections(template_id):
    """The general template keeps the writer's default structure."""
    return None if (template_id or "general") == "general" else get_template(template_id)["sections"]

# Critic loop budget. One revision round fits the free tier's daily quota;
# more rounds cost a full report rewrite each.
MAX_REVISIONS = 1
REVISE_IF_UNSUPPORTED = 0.2   # share of checked citations


def merge_usage(a: dict, b: dict) -> dict:
    """Reducer: nodes return the tokens *they* used; the state keeps the sum."""
    return {k: (a or {}).get(k, 0) + (b or {}).get(k, 0) for k in set(a or {}) | set(b or {})}


def merge_usage_by_node(a: dict, b: dict) -> dict:
    """Reducer: per-node token tallies, summed when a node runs more than once."""
    out = {k: dict(v) for k, v in (a or {}).items()}
    for node, usage in (b or {}).items():
        out[node] = merge_usage(out.get(node, {}), usage)
    return out


class ResearchState(TypedDict, total=False):
    query: str
    review_plan: bool                              # pause for the user to approve the plan
    template: str                                  # research type (backend/templates.py)
    plan: dict
    sources: Annotated[list[dict], operator.add]   # nodes append; never overwrite
    sources_text: str
    analysis: str
    chart_data: list[dict] | None
    chart_title: str | None
    draft: str
    claims: list[dict]
    verdicts: dict[int, bool]
    verify_cache: dict[str, bool]                  # sentence -> supported; never re-check
    critic_queries: list[str]
    revision_attempts: int
    revisions: int
    unsupported_before: int
    critic_error: str | None
    report: str
    citation_check: dict
    safety: dict
    token_usage: Annotated[dict, merge_usage]
    usage_by_node: Annotated[dict, merge_usage_by_node]   # where the tokens go
    trace: Annotated[list[dict], operator.add]            # one span per node run
    started_at: float


# ----- helpers ----------------------------------------------------------------

def _runtime(config: RunnableConfig):
    c = config["configurable"]
    return c["notify"], c["cancel_event"]


async def _step(config, agent_name, message, agent, task):
    """Run one CrewAI agent step in a worker thread; return (output, usage)."""
    notify, cancel_event = _runtime(config)
    await notify(agent_name, "active", message)
    output = await asyncio.to_thread(_run_step, agent, task, cancel_event)
    u = getattr(output, "token_usage", None)
    usage = {k: getattr(u, k, 0) or 0 for k in ("prompt_tokens", "completion_tokens", "total_tokens")}
    return output, usage


def _source_index(sources):
    # Titles alone made the writer guess which number fits a claim; a short
    # excerpt shows what each source actually says.
    return "\n".join(wrap_source(x["id"], x["title"], x["content"][:220]) for x in sources)


def _unsupported(state):
    verdicts = state.get("verdicts") or {}
    return [c for c in state.get("claims", []) if verdicts.get(c["id"]) is False]


# ----- nodes ------------------------------------------------------------------

async def plan_node(state: ResearchState, config: RunnableConfig):
    notify, _ = _runtime(config)
    planner = create_planner_agent()
    out, usage = await _step(config, "planner", "Breaking down your research question...",
                             planner, create_planner_task(planner, state["query"], get_template(state.get("template"))["focus"]))
    plan = out.pydantic
    if plan is None:
        raise ValueError("The planner did not return a valid research plan.")
    await notify("planner", "done", "\n".join(f"- {t.title}" for t in plan.sub_tasks))
    return {"plan": plan.model_dump(), "token_usage": usage}


async def review_node(state: ResearchState, config: RunnableConfig):
    """Human in the loop: pause so the user can edit or approve the plan.

    interrupt() saves the graph's state in the checkpointer and stops the run;
    the caller shows the plan to the user and resumes the graph with
    Command(resume=<decision>). The decision is either {"plan": edited_plan}
    or {} to keep the plan as it is.
    """
    from backend.agents.planner_agent import ResearchPlan
    if not state.get("review_plan"):
        return {}
    decision = interrupt({"plan": state["plan"]}) or {}
    if decision.get("plan"):
        plan = ResearchPlan.model_validate(decision["plan"])   # never trust client input
        notify, _ = _runtime(config)
        await notify("planner", "done", "Plan edited by you:\n" + "\n".join(f"- {t.title}" for t in plan.sub_tasks))
        return {"plan": plan.model_dump()}
    return {}


async def search_node(state: ResearchState, config: RunnableConfig):
    # Fan-out retrieval: every planned query runs at once, with no LLM in the
    # loop, so this step takes seconds and spends no model tokens.
    from backend.agents.planner_agent import ResearchPlan
    notify, cancel_event = _runtime(config)
    if cancel_event.is_set():
        raise asyncio.CancelledError()
    plan = ResearchPlan.model_validate(state["plan"])
    await notify("search", "active", "Searching all sub-questions in parallel...")
    text, sources, failed = await fan_out_search(plan)

    # The user's uploaded PDFs: the best passages for each sub-question.
    doc_chunks = config["configurable"].get("doc_chunks") or []
    if doc_chunks:
        await notify("search", "active", "Searching your documents...")
        doc_sources = await asyncio.to_thread(_search_documents, plan, doc_chunks, len(sources))
        if doc_sources:
            sources = doc_sources + sources                        # documents first
            for i, src in enumerate(sources, 1):
                src["id"] = i
            text = format_sources(sources)

    note = f"{len(sources)} unique sources from {len(plan.sub_tasks)} sub-questions"
    if failed:
        note += f" ({failed} queries failed)"
    await notify("search", "done", note)
    return {"sources_text": text, "sources": sources}


DOC_PASSAGES_PER_SUBTASK = 3


def _search_documents(plan, chunks, _offset):
    """Hybrid search (BM25 + embeddings, reranked) per sub-question over the
    user's chunks; returns them shaped like web sources."""
    seen, found = set(), []
    for task in plan.sub_tasks:
        query = f"{task.title}. {task.search_queries[0]}"
        for c in hybrid_search(query, chunks, k=DOC_PASSAGES_PER_SUBTASK):
            key = (c["document_id"], c["chunk_index"])
            if key in seen:
                continue
            seen.add(key)
            found.append(sanitize_source({
                "id": 0, "sub_task": task.title, "query": query, "tool": "document",
                "title": f"{c['document_name']}, page {c['page']}",
                "url": f"#document-{c['document_id']}-page-{c['page']}-{c['chunk_index']}",
                "content": c["content"][:450],
            }))
    return found


async def analyze_node(state: ResearchState, config: RunnableConfig):
    notify, _ = _runtime(config)
    analyzer = create_analyzer_agent()
    out, usage = await _step(config, "analyzer", "Analyzing sources and extracting insights...",
                             analyzer, create_analyzer_task(analyzer, state["sources_text"]))
    analysis = str(out)
    update = {"chart_data": None, "chart_title": None}
    try:
        chart_out, chart_usage = await _step(config, "analyzer", "Extracting chart data...",
                                             analyzer, create_chart_task(analyzer, analysis))
        usage = merge_usage(usage, chart_usage)
        chart = chart_out.pydantic
        points = [p.model_dump() for p in chart.chart_data] if chart else []
        if len(points) >= 2:
            update = {"chart_data": points, "chart_title": chart.chart_title}
            # Saved reports rebuild their chart from this block (see App.jsx).
            analysis += "\n\n## Visualization Data\n```json\n" + json.dumps(points) + "\n```"
    except (RunCancelled, asyncio.CancelledError):
        raise
    except Exception as e:
        # A chart is optional: never fail the whole report over it.
        print(f"⚠️ Chart extraction failed: {e}")
    await notify("analyzer", "done", analysis)
    return {"analysis": analysis, "token_usage": usage, **update}


async def write_node(state: ResearchState, config: RunnableConfig):
    writer = create_writer_agent()
    out, usage = await _step(
        config, "writer", "Writing your research report...", writer,
        create_writer_task(writer, state["query"], state["analysis"], _source_index(state["sources"]),
                           _sections(state.get("template"))),
    )
    return {"draft": strip_own_references(str(out)), "token_usage": usage}


async def verify_node(state: ResearchState, config: RunnableConfig):
    """Check each cited sentence against its source, in small batches."""
    agent_name = "critic" if state.get("revision_attempts") else "writer"
    claims = extract_claims(state["draft"])[:MAX_CLAIMS]
    cache = dict(state.get("verify_cache") or {})
    todo = [c for c in claims if c["raw"] not in cache]
    by_id = {x["id"]: x for x in state["sources"]}
    usage = {}
    try:
        # Batches keep each prompt small and each answer short: with 25 claims
        # at once the model ran out of output room mid-list.
        for i in range(0, len(todo), VERIFY_BATCH):
            batch = todo[i:i + VERIFY_BATCH]
            verifier = create_verifier_agent()
            out, u = await _step(config, agent_name,
                                 f"Checking citations {i + 1}-{i + len(batch)} of {len(todo)}...",
                                 verifier, create_verify_task(verifier, batch, by_id))
            usage = merge_usage(usage, u)
            for claim_id, ok in parse_verdicts(str(out)).items():
                match = next((c for c in batch if c["id"] == claim_id), None)
                if match:
                    cache[match["raw"]] = ok
    except (RunCancelled, asyncio.CancelledError):
        raise
    except Exception as e:
        # Verification is a quality check: never lose the report over it.
        print(f"⚠️ Citation check failed: {e}")
    verdicts = {c["id"]: cache[c["raw"]] for c in claims if c["raw"] in cache}
    update = {"claims": claims, "verdicts": verdicts, "verify_cache": cache, "token_usage": usage}
    if "unsupported_before" not in state:
        update["unsupported_before"] = sum(1 for ok in verdicts.values() if ok is False)
    return update


async def critic_node(state: ResearchState, config: RunnableConfig):
    """Plan follow-up searches for the unsupported claims and run them."""
    notify, _ = _runtime(config)
    attempts = state.get("revision_attempts", 0) + 1
    unsupported = _unsupported(state)
    await notify("writer", "done", "Draft written; sending it to the critic.")
    try:
        critic = create_critic_agent()
        out, usage = await _step(
            config, "critic", f"{len(unsupported)} claims lack support; planning follow-up searches...",
            critic, create_critic_task(critic, state["query"], unsupported),
        )
        queries = parse_queries(str(out))
        new_sources = []
        if queries:
            await notify("critic", "active", f"Searching: {'; '.join(queries)}")
            new_sources = await follow_up_search(queries, state["sources"])
        return {"revision_attempts": attempts, "critic_queries": queries,
                "sources": new_sources, "token_usage": usage}
    except (RunCancelled, asyncio.CancelledError):
        raise
    except Exception as e:
        return {"revision_attempts": attempts, "critic_error": str(e)}


async def revise_node(state: ResearchState, config: RunnableConfig):
    """Rewrite only the flagged sentences, using all sources including new ones."""
    unsupported = _unsupported(state)
    try:
        writer = create_writer_agent()
        out, usage = await _step(
            config, "critic",
            f"Revising {len(unsupported)} claims with {len(state['critic_queries'])} follow-up searches...",
            writer, create_revision_task(writer, unsupported, _source_index(state["sources"])),
        )
        draft, changed = apply_revisions(state["draft"], unsupported, str(out))
        if not changed:
            return {"critic_error": "The revision returned no usable replacements.", "token_usage": usage}
        return {"draft": draft, "revisions": state.get("revisions", 0) + 1, "token_usage": usage}
    except (RunCancelled, asyncio.CancelledError):
        raise
    except Exception as e:
        # The critic improves a report that already exists; if it fails (e.g.
        # quota), keep the verified draft instead of losing it.
        return {"critic_error": str(e)}


async def finalize_node(state: ResearchState, config: RunnableConfig):
    notify, _ = _runtime(config)
    unsupported = len(_unsupported(state))
    if state.get("critic_error"):
        print(f"⚠️ Critic loop stopped, keeping the previous draft: {state['critic_error']}")
    if state.get("revisions"):
        await notify("critic", "done",
                     f"Revised the draft: unsupported claims {state.get('unsupported_before', 0)} → {unsupported}")
    else:
        await notify("critic", "done", "Citations held up; no revision needed.")
    # Output check: drop images and links the model added that aren't sources.
    draft, removed = clean_report(state["draft"], {s["url"] for s in state["sources"]})
    claims = [c for c in state["claims"] if c["raw"] in draft]
    report, check = apply_verdicts(draft, claims, state.get("verdicts"), state["sources"])
    safety = {"flagged_sources": sum(1 for s in state["sources"] if s.get("flagged")),
              "removed_from_report": removed}
    await notify("writer", "done", report)
    return {"report": report, "citation_check": check, "safety": safety}


# ----- routers ----------------------------------------------------------------

def route_after_verify(state: ResearchState) -> str:
    if state.get("critic_error") or state.get("revision_attempts", 0) >= MAX_REVISIONS:
        return "finalize"
    checked = list((state.get("verdicts") or {}).values())
    bad = checked.count(False)
    needs = bad >= 2 and bad / max(len(checked), 1) > REVISE_IF_UNSUPPORTED
    return "critic" if needs else "finalize"


def route_after_critic(state: ResearchState) -> str:
    return "revise" if state.get("critic_queries") and not state.get("critic_error") else "finalize"


def route_after_revise(state: ResearchState) -> str:
    return "finalize" if state.get("critic_error") else "verify"


def _tracked(name, fn):
    """Wrap a node to record a trace span (start, duration, tokens) and its
    token usage under its own name. Nodes that run twice (verify after a
    revision) get two spans."""
    async def node(state, config):
        start = time.time()
        update = await fn(state, config)
        span = {"node": name, "start_s": round(start - state.get("started_at", start), 2),
                "duration_s": round(time.time() - start, 2),
                "tokens": (update.get("token_usage") or {}).get("total_tokens", 0)}
        update["trace"] = [span]
        if update.get("token_usage"):
            update["usage_by_node"] = {name: update["token_usage"]}
        return update
    return node


_checkpointer = InMemorySaver()


def build_graph():
    g = StateGraph(ResearchState)
    for name, fn in [("plan", plan_node), ("review", review_node), ("search", search_node), ("analyze", analyze_node),
                     ("write", write_node), ("verify", verify_node), ("critic", critic_node),
                     ("revise", revise_node), ("finalize", finalize_node)]:
        g.add_node(name, _tracked(name, fn))
    g.add_edge(START, "plan")
    g.add_edge("plan", "review")
    g.add_edge("review", "search")
    g.add_edge("search", "analyze")
    g.add_edge("analyze", "write")
    g.add_edge("write", "verify")
    g.add_conditional_edges("verify", route_after_verify, ["critic", "finalize"])
    g.add_conditional_edges("critic", route_after_critic, ["revise", "finalize"])
    g.add_conditional_edges("revise", route_after_revise, ["verify", "finalize"])
    g.add_edge("finalize", END)
    # The checkpointer stores each run's state after every node, which is what
    # lets a paused run (review) resume where it stopped.
    return g.compile(checkpointer=_checkpointer)


research_graph = build_graph()


async def run_graph(query: str, notify, cancel_event, review_plan=None, doc_chunks=None,
                    template=None) -> dict[str, Any]:
    """Run the graph to the end. If `review_plan` (an async function taking the
    plan and returning a decision) is given, the run pauses after planning and
    resumes with the user's decision."""
    thread_id = str(uuid.uuid4())
    config = {"configurable": {"notify": notify, "cancel_event": cancel_event, "thread_id": thread_id,
                               "doc_chunks": doc_chunks}}
    try:
        result = await research_graph.ainvoke(
            {"query": query, "review_plan": review_plan is not None, "template": template or "general",
             "sources": [], "token_usage": {},
             "trace": [], "started_at": time.time()},
            config,
        )
        while result.get("__interrupt__"):
            payload = result["__interrupt__"][0].value
            decision = await review_plan(payload["plan"]) or {}
            # Never resume with an empty value: LangGraph treats {} as "no
            # answer yet" and pauses again, which looped forever.
            result = await research_graph.ainvoke(Command(resume={"approved": True, **decision}), config)
        return result
    finally:
        _checkpointer.delete_thread(thread_id)   # in-memory: free the run's saved state
