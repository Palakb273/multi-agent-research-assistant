"""Extra research tools: Wikipedia, arXiv and a full-page reader.

All free and keyless. Each search returns the same shape as web search,
a list of {"title", "url", "content"}, so the fan-out code treats every tool
the same way.

WHY a page reader: a search engine's snippet is often a page's menu or intro,
not the part that answers the question. Reading the page and keeping the
passage that best matches the query gives the analyzer, writer and verifier
evidence that actually contains the claim.
"""

import logging
import re
import xml.etree.ElementTree as ET

import os

import httpx

logger = logging.getLogger(__name__)

TIMEOUT = 10
# Wikimedia asks every client to identify itself with a way to contact its
# operator; set CONTACT_URL (e.g. your repository URL) in .env.
USER_AGENT = f"MultiAgentResearchAssistant/1.0 ({os.getenv('CONTACT_URL', 'open-source research assistant')})"
WORD = re.compile(r"[a-z0-9]+")
STOPWORDS = set("the a an of and or to in on for is are was were be by with as at from that this what how why which".split())


def search_wikipedia(query: str, limit: int = 2) -> list[dict]:
    """Top Wikipedia articles for the query, with their plain-text extracts."""
    params = {
        "action": "query", "format": "json", "generator": "search", "gsrsearch": query,
        "gsrlimit": limit, "prop": "extracts|info", "explaintext": 1, "exchars": 3000,
        "inprop": "url",
    }
    r = httpx.get("https://en.wikipedia.org/w/api.php", params=params, timeout=TIMEOUT,
                  headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    pages = (r.json().get("query") or {}).get("pages", {}).values()
    pages = sorted(pages, key=lambda p: p.get("index", 0))
    return [{"title": f"{p['title']} (Wikipedia)", "url": p["fullurl"],
             "content": best_passage(p.get("extract", ""), query)}
            for p in pages if p.get("extract")]


def search_arxiv(query: str, limit: int = 3) -> list[dict]:
    """Recent-relevance arXiv papers: title, abstract and link."""
    r = httpx.get("https://export.arxiv.org/api/query", timeout=TIMEOUT,
                  params={"search_query": f"all:{query}", "max_results": limit,
                          "sortBy": "relevance"},
                  headers={"User-Agent": USER_AGENT}, follow_redirects=True)
    r.raise_for_status()
    ns = {"a": "http://www.w3.org/2005/Atom"}
    results = []
    for entry in ET.fromstring(r.text).findall("a:entry", ns):
        title = " ".join((entry.findtext("a:title", "", ns) or "").split())
        summary = " ".join((entry.findtext("a:summary", "", ns) or "").split())
        url = entry.findtext("a:id", "", ns)
        if title and url:
            results.append({"title": f"{title} (arXiv)", "url": url,
                            "content": best_passage(summary, query)})
    return results


def read_page(url: str) -> str | None:
    """Fetch a page and return its main text (navigation and ads removed)."""
    import trafilatura
    try:
        r = httpx.get(url, timeout=TIMEOUT, follow_redirects=True, headers={"User-Agent": USER_AGENT})
        if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
            return None
        return trafilatura.extract(r.text, include_comments=False, include_tables=False)
    except Exception as e:   # a slow or blocked page shouldn't stop the run
        logger.info("Page read failed for %s: %s", url, e)
        return None


def _terms(text: str) -> set[str]:
    return {w for w in WORD.findall(text.lower()) if w not in STOPWORDS and len(w) > 2}


def best_passage(text: str, query: str, size: int = 450) -> str:
    """The `size`-character window of `text` that shares the most words with
    the query. Windows start at sentence boundaries so passages read cleanly."""
    text = " ".join((text or "").split())
    if len(text) <= size:
        return text
    want = _terms(query)
    starts = [0] + [m.end() for m in re.finditer(r"[.!?]\s+", text)]
    best, best_score = text[:size], (-1, 0)
    for start in starts:
        window = text[start:start + size]
        overlap = len(want & _terms(window))
        # Ties go to the window whose first matching word comes soonest, so a
        # passage doesn't open with an unrelated sentence.
        first = min((i for i, w in enumerate(WORD.findall(window.lower())) if w in want), default=size)
        score = (overlap, -first)
        if score > best_score:
            best, best_score = window, score
    return best.strip()
