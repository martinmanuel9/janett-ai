"""Hybrid passage search: keyword matches and nearest vectors, fused by reciprocal rank."""

import logging
import sqlite3
from typing import TYPE_CHECKING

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
    no embedder, no vector index, no vectors for `corpus`, vectors from another model, or the query can't be embedded.
    """
    keyword = keyword_chunks(store, query, corpus, CANDIDATES)
    if embedder is None or not store.vectors_available or not store.vector_count(corpus):
        return keyword[:k]
    if _vector_model(store.get_meta(f"vec:{corpus}")) != embedder.name:
        return keyword[:k]  # mixing vectors from two models ranks nonsense (D55)
    try:
        nearest = store.nearest_chunks(corpus, embedder.embed([query])[0], CANDIDATES, model=embedder.name)
    except (EmbeddingError, sqlite3.Error) as exc:
        _log.warning("vector search failed; using keywords only: %s", exc)
        return keyword[:k]
    scores: dict[str, float] = {}
    by_id: dict[str, Chunk] = {}
    for ranking in (keyword, nearest):
        for rank, chunk in enumerate(ranking, start=1):
            scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0.0) + 1 / (RRF_K + rank)
            by_id.setdefault(chunk.chunk_id, chunk)
    return [by_id[i] for i in sorted(scores, key=lambda i: -scores[i])[:k]]


def _vector_model(marker: str | None) -> str | None:
    """Returns the model name in a `vec:{corpus}` marker, which `embed_corpus` writes as `name:dimension:digest`."""
    return marker.rsplit(":", 2)[0] if marker and marker.count(":") >= 2 else None
