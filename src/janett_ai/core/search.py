"""Hybrid passage search: keyword matches and nearest vectors, fused by reciprocal rank."""

import logging
import re
from typing import TYPE_CHECKING

import psycopg

from janett_ai.core.chunks import Chunk, keyword_chunks
from janett_ai.core.embeddings import Embedder, EmbeddingError

if TYPE_CHECKING:
    from janett_ai.core.requirements import Requirement
    from janett_ai.core.store import Store

_log = logging.getLogger(__name__)
RRF_K = 60
CANDIDATES = 20
# The imported standard requirements come from the DIS standard (IEEE 1278.1); no other protocol has any.
STANDARD_PROTOCOL = "dis"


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


def _standard_vectors(store: "Store", embedder: Embedder | None) -> bool:
    return embedder is not None and store.vectors_available and bool(store.vector_count("standard", embedder.name))


def search_standard(
    store: "Store",
    embedder: Embedder | None,
    query: str,
    *,
    level: str | None = None,
    status: str | None = None,
    k: int = 10,
    candidates: int = CANDIDATES,
) -> list[dict]:
    """Returns up to `k` current standard requirements for `query`, best first.

    Each ranking contributes `max(CANDIDATES, candidates)` rows to the fusion, so deep paging needs a larger `candidates`.

    Each row has `requirement_id`, `revision`, `level`, `status`, `context`, `text`, `pdu_types`, `fields`, and
    `not_checkable`. Fuses keyword and vector rankings like `search_passages`, and falls back to keywords alone in the
    same cases. `level` and `status` filter the rows.
    """
    depth = max(CANDIDATES, candidates)
    words = re.findall(r"[A-Za-z0-9]+", query)
    keyword = store.search_standard_fts(query.strip(), words, depth, level, status) if words else []
    if embedder is None or not _standard_vectors(store, embedder):
        return keyword[:k]
    try:
        nearest = store.nearest_standard(
            embedder.embed([query])[0], depth, model=embedder.name, level=level, status=status
        )
    except (EmbeddingError, psycopg.Error) as exc:
        _log.warning("standard vector search failed; using keywords only: %s", exc)
        return keyword[:k]
    scores: dict[str, float] = {}
    by_id: dict[str, dict] = {}
    for ranking in (keyword, nearest):
        for rank, row in enumerate(ranking, start=1):
            key = row["requirement_id"]
            scores[key] = scores.get(key, 0.0) + 1 / (RRF_K + rank)
            by_id.setdefault(key, row)
    return [by_id[i] for i in sorted(scores, key=lambda i: -scores[i])[:k]]


def related_standard(store: "Store", embedder: Embedder | None, requirement: "Requirement", k: int = 5) -> list[dict]:
    """Returns the `k` current standard requirements nearest to the requirement's title and text, closest first.

    The standard requirements are DIS requirements, so an IPv6 requirement has none. Returns `[]` also when there is
    no embedder, no vectors from its model, a database error, or a text that can't be embedded.
    """
    if requirement.protocol != STANDARD_PROTOCOL or embedder is None or not _standard_vectors(store, embedder):
        return []
    try:
        vector = embedder.embed([f"{requirement.title} {requirement.text}"])[0]
        return store.nearest_standard(vector, k, model=embedder.name)
    except (EmbeddingError, psycopg.Error) as exc:
        _log.warning("related standard requirements unavailable: %s", exc)
        return []
