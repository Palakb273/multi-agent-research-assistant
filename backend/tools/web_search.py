import logging
from typing import Type

from crewai.tools import BaseTool
from pydantic import BaseModel, Field

from backend.config import TAVILY_API_KEY

logger = logging.getLogger(__name__)

MAX_RESULTS = 4
# Every tool result is appended to the agent's prompt, and Groq's free tier allows
# ~8k tokens per minute, so results are kept short.
MAX_CONTENT_CHARS = 450


class SearchUnavailableError(RuntimeError):
    """No search provider is usable. Research without sources is not allowed."""


def _search_tavily(query: str) -> list[dict]:
    from tavily import TavilyClient

    client = TavilyClient(api_key=TAVILY_API_KEY)
    response = client.search(query=query, max_results=MAX_RESULTS)
    return [
        {"title": r.get("title", ""), "url": r.get("url", ""), "content": r.get("content", "")}
        for r in response.get("results", [])
    ]


def _search_duckduckgo(query: str) -> list[dict]:
    from ddgs import DDGS

    results = DDGS(timeout=10).text(query, max_results=MAX_RESULTS)
    return [
        {"title": r.get("title", ""), "url": r.get("href", ""), "content": r.get("body", "")}
        for r in results
    ]


def search_web(query: str) -> tuple[str, list[dict]]:
    """Try Tavily first, then DuckDuckGo. Returns (provider_name, results)."""
    providers = []
    if TAVILY_API_KEY:
        providers.append(("tavily", _search_tavily))
    providers.append(("duckduckgo", _search_duckduckgo))

    errors = []
    for name, fn in providers:
        try:
            results = fn(query)
            if results:
                return name, results
            errors.append(f"{name}: no results")
        except Exception as e:
            logger.warning("Search provider %s failed: %s", name, e)
            errors.append(f"{name}: {e}")

    raise SearchUnavailableError("All search providers failed -> " + "; ".join(errors))


def format_results(results: list[dict]) -> str:
    lines = []
    for i, r in enumerate(results, 1):
        content = r["content"][:MAX_CONTENT_CHARS].strip()
        lines.append(f"[{i}] {r['title']}\nURL: {r['url']}\n{content}")
    return "\n\n".join(lines)


class WebSearchInput(BaseModel):
    query: str = Field(..., description="A focused web search query.")


class WebSearchTool(BaseTool):
    name: str = "web_search"
    description: str = (
        "Search the live web. Returns up to 4 results, each with a title, URL "
        "and content excerpt. Always cite the URL of any fact you use."
    )
    args_schema: Type[BaseModel] = WebSearchInput

    def _run(self, query: str) -> str:
        provider, results = search_web(query)
        logger.info("web_search via %s: %r -> %d results", provider, query, len(results))
        return format_results(results)
