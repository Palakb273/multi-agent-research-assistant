"""Hybrid retrieval over a user's document chunks.

    query -> BM25 (keywords)  --+
                                 +--> reciprocal rank fusion --> rerank --> top k
    query -> embeddings (meaning)+

WHY hybrid: keyword search finds exact terms (names, numbers, jargon) but
misses paraphrases; embeddings find paraphrases but can miss exact terms.
Fusing the two rankings covers both. A small cross-encoder reranker then reads
query and passage together, which judges relevance better than either.

Everything runs locally on CPU (ONNX), so there is no API cost. Embeddings can
be switched off with ENABLE_EMBEDDINGS=false to save ~175 MB of memory (e.g. on
a 512 MB free host); retrieval then uses BM25 + reranking only.
"""

import logging
import math
import os
import re
import threading

logger = logging.getLogger(__name__)

EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"      # 384 dimensions
RERANK_MODEL = "ms-marco-TinyBERT-L-2-v2"        # ~4 MB cross-encoder
RRF_K = 60            # standard constant for reciprocal rank fusion
CANDIDATES = 20       # fused candidates passed to the reranker
TOKEN = re.compile(r"[a-z0-9]+")

_lock = threading.Lock()
_embedder = None
_reranker = None


def embeddings_enabled() -> bool:
    # The embedding model adds ~130 MB, which with a running report can push
    # Render's free 512 MB instance over its limit and restart it mid-run.
    # So on Render (which sets RENDER=true) it is off unless explicitly enabled.
    default = "false" if os.getenv("RENDER") else "true"
    return os.getenv("ENABLE_EMBEDDINGS", default).lower() not in ("0", "false", "no")


def _get_embedder():
    global _embedder
    with _lock:
        if _embedder is None:
            from fastembed import TextEmbedding
            _embedder = TextEmbedding(EMBEDDING_MODEL)
        return _embedder


def _get_reranker():
    global _reranker
    with _lock:
        if _reranker is None:
            from flashrank import Ranker
            _reranker = Ranker(model_name=RERANK_MODEL)
        return _reranker


def embed(texts: list[str]) -> list[list[float]] | None:
    """Embeddings for texts, or None when embeddings are switched off."""
    if not embeddings_enabled() or not texts:
        return None
    return [[round(float(x), 5) for x in v] for v in _get_embedder().embed(texts)]


def _tokens(text: str) -> list[str]:
    return TOKEN.findall(text.lower())


def _cosine(a, b) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _ranking(scores: list[float]) -> list[int]:
    return sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)


def hybrid_search(query: str, chunks: list[dict], k: int = 4, rerank: bool = True) -> list[dict]:
    """Top-k chunks for the query. Each chunk needs "content" and may have "embedding"."""
    if not chunks:
        return []
    from rank_bm25 import BM25Okapi

    tokenized = [_tokens(c["content"]) or ["_"] for c in chunks]
    query_terms = set(_tokens(query))
    scores = list(BM25Okapi(tokenized).get_scores(list(query_terms)))
    # Only chunks that share a query word get a keyword vote. Without this, a
    # query matching nothing ranks every chunk at score 0 in arbitrary order,
    # pushing irrelevant chunks into the fusion. (Not "score > 0": in a tiny
    # collection BM25 gives words found in every chunk a negative weight.)
    rankings = [[i for i in _ranking(scores) if query_terms & set(tokenized[i])]]

    with_vectors = [c.get("embedding") for c in chunks]
    if embeddings_enabled() and all(with_vectors):
        q = embed([query])[0]
        rankings.append(_ranking([_cosine(q, v) for v in with_vectors]))

    # Reciprocal rank fusion: a chunk scores 1/(k + rank) in each ranking.
    fused: dict[int, float] = {}
    for ranking in rankings:
        for rank, i in enumerate(ranking):
            fused[i] = fused.get(i, 0.0) + 1.0 / (RRF_K + rank + 1)
    candidates = sorted(fused, key=fused.get, reverse=True)[:CANDIDATES]

    if rerank and len(candidates) > 1:
        try:
            from flashrank import RerankRequest
            passages = [{"id": i, "text": chunks[i]["content"]} for i in candidates]
            ranked = _get_reranker().rerank(RerankRequest(query=query, passages=passages))
            candidates = [r["id"] for r in ranked]
        except Exception as e:   # the reranker is an improvement, not a requirement
            logger.warning("Reranking skipped: %s", e)

    return [chunks[i] for i in candidates[:k]]
