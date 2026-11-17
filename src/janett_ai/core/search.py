"""Hybrid passage search: keyword matches and nearest vectors, fused by reciprocal rank."""

import logging
from typing import TYPE_CHECKING

import psycopg

from janett_ai.core.chunks import Chunk, keyword_chunks
from janett_ai.core.embeddings import Embedder, EmbeddingError

if TYPE_CHECKING:
    from janett_ai.core.store import Store

_log = logging.getLogger(__name__)
RRF_K = 60
CANDIDATES = 20


def search_passages(store: "Store", embedder: Embedder | None, query: str, corpus: str, k: int = 5) -> list[Chunk]:
    """Returns up to `k` passages of `corpus`, best first.

    Fuses keyword and vector rankings with reciprocal rank fusion. Falls back to keyword results alone when there is
    no embedder, no vectors from this embedder's model for `corpus`, a database error, or a query that can't be embedded.
    """
    keyword = keyword_chunks(store, query, corpus, CANDIDATES)
    if embedder is None or not store.vectors_available or not store.vector_count(corpus, embedder.name):
        return keyword[:k]  # vectors from another model rank nonsense (D55), so only this model's count
    try:
        nearest = store.nearest_chunks(corpus, embedder.embed([query])[0], CANDIDATES, model=embedder.name)
    except (EmbeddingError, psycopg.Error) as exc:
        _log.warning("vector search failed; using keywords only: %s", exc)
        return keyword[:k]
    scores: dict[str, float] = {}
    by_id: dict[str, Chunk] = {}
    for ranking in (keyword, nearest):
        for rank, chunk in enumerate(ranking, start=1):
            scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0.0) + 1 / (RRF_K + rank)
            by_id.setdefault(chunk.chunk_id, chunk)
    return [by_id[i] for i in sorted(scores, key=lambda i: -scores[i])[:k]]
