"""MCP server: use the research agents as tools from any MCP client.

The Model Context Protocol lets AI assistants and editors (Cursor, VS Code,
and other MCP clients) discover and call tools. This server exposes two:

    research(question)      the full pipeline: plan, search, analyze, write,
                            verify citations, critic loop -> cited report
    search_sources(question) parallel search only (no LLM, no quota): numbered
                            sources the calling assistant can read itself

Run it over stdio (how desktop clients start local servers):
    python -m backend.mcp_server

It reads the same .env as the API (GROQ_API_KEY, TAVILY_API_KEY). Supabase is
not used: MCP runs are local and not saved to anyone's history.
"""

import contextlib
import sys

from mcp.server.fastmcp import FastMCP

# Import the pipeline at startup, not inside the first tool call. Importing
# it lazily (CrewAI sets up telemetry and signal handlers on first use) made
# the server process exit in the middle of a call; importing here fixes that.
from backend.agents.planner_agent import ResearchPlan, SubTask
from backend.crew import run_research
from backend.tools.parallel_search import fan_out_search

mcp = FastMCP("research-assistant")

MAX_QUESTION_CHARS = 500


def _quiet():
    """Send the pipeline's progress prints to stderr. Over stdio, stdout carries
    only MCP protocol messages; a stray print would corrupt the stream."""
    return contextlib.redirect_stdout(sys.stderr)


def _check(question: str) -> str:
    question = " ".join((question or "").split())
    if not question:
        raise ValueError("Ask a research question.")
    return question[:MAX_QUESTION_CHARS]


@mcp.tool()
async def research(question: str) -> str:
    """Research a question with a team of AI agents and return a Markdown report
    with inline citations checked against their sources. Takes 1-4 minutes."""
    with _quiet():
        result = await run_research(_check(question))
    check = result.get("citation_check") or {}
    footer = (f"\n\n---\nCitations checked: {check.get('supported', 0)} supported, "
              f"{check.get('unsupported', 0)} unsupported, out of {check.get('claims', 0)}.")
    return result["report"] + footer


@mcp.tool()
async def search_sources(question: str) -> str:
    """Search the web, Wikipedia and arXiv in parallel for a question and return
    numbered sources with the most relevant passage of each. Fast; uses no LLM."""
    question = _check(question)
    plan = ResearchPlan(sub_tasks=[SubTask(title=question, description=question,
                                           search_queries=[question], tools=["wikipedia", "arxiv"])])
    with _quiet():
        text, sources, failed = await fan_out_search(plan)
    note = f"\n\n({len(sources)} sources" + (f"; {failed} searches failed" if failed else "") + ")"
    return text + note


if __name__ == "__main__":
    mcp.run()
