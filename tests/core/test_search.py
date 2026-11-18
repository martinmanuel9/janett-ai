import random
import time

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from janett_ai.api.app import create_app
from janett_ai.core.chunks import Chunk, keyword_chunks
from janett_ai.core.embeddings import EmbeddingError, EmbeddingWorker, HashEmbedder, OllamaEmbedder, embed_pending
from janett_ai.core.provider import FakeProvider
from janett_ai.core.requirements import Requirement
from janett_ai.core.search import related_standard, search_passages, search_standard
from janett_ai.core.standard import StandardRequirement
from janett_ai.core.store import EMBED_DIM, _vector_text

TARGET = "The quartz lattice resists drift under load."
PARAPHRASE = "how steady crystal grids behave"


class FakeEmbedder:
    name = "fake"
    dimension = EMBED_DIM

    def embed(self, texts):
        pad = [0.0] * (EMBED_DIM - 3)
        return [([1.0, 0.0, 0.0] if t in (TARGET, PARAPHRASE) else [0.0, 1.0, 0.0]) + pad for t in texts]


class FailingEmbedder(FakeEmbedder):
    def embed(self, texts):
        raise EmbeddingError("down")


@pytest.fixture
def store(make_store):
    s = make_store()
    s.replace_chunks(
        "ipv6",
        [
            Chunk("ipv6", "x#1", "x", 1, 0, 1, TARGET),
            Chunk("ipv6", "x#2", "x", 2, 0, 1, "Amber fields are unrelated to this question."),
            Chunk("ipv6", "x#3", "x", 3, 0, 1, "Another invented passage with other words."),
        ],
    )
    return s


def test_hybrid_finds_a_paraphrase_that_keyword_search_misses(store):
    embedder = FakeEmbedder()
    embed_pending(store, embedder, "ipv6")
    assert "x#1" not in [c.chunk_id for c in keyword_chunks(store, PARAPHRASE, "ipv6", 5)]
    found = search_passages(store, embedder, PARAPHRASE, "ipv6")
    assert found[0].chunk_id == "x#1"


def test_hybrid_ranks_a_chunk_found_by_both_sides_first(store):
    embedder = HashEmbedder()
    embed_pending(store, embedder, "ipv6")
    found = search_passages(store, embedder, "quartz lattice drift", "ipv6", k=2)
    assert found[0].chunk_id == "x#1"
    assert len(found) <= 2


def test_search_falls_back_to_keywords_when_embedding_fails(store):
    embed_pending(store, FakeEmbedder(), "ipv6")
    expected = keyword_chunks(store, "quartz lattice", "ipv6", 5)
    assert expected
    assert search_passages(store, FailingEmbedder(), "quartz lattice", "ipv6") == expected


def test_search_falls_back_when_no_embedder_or_no_vectors(store):
    expected = keyword_chunks(store, "quartz", "ipv6", 5)
    assert search_passages(store, None, "quartz", "ipv6") == expected
    assert search_passages(store, FakeEmbedder(), "quartz", "ipv6") == expected  # nothing embedded yet


def test_search_falls_back_when_vectors_are_unavailable(store):
    embed_pending(store, FakeEmbedder(), "ipv6")
    store.vectors_available = False
    assert search_passages(store, FakeEmbedder(), "quartz", "ipv6") == keyword_chunks(store, "quartz", "ipv6", 5)


def test_app_starts_when_ollama_is_down(make_store):
    store = make_store()
    embedder = OllamaEmbedder("bge-m3", "http://127.0.0.1:9")
    app = create_app(store, FakeProvider([]), "secret", set(), embedder=embedder)
    with TestClient(app, headers={"X-API-Key": "secret"}) as client:
        assert client.get("/health").status_code == 200
    assert search_passages(store, embedder, "hop limit decremented", "ipv6")


def test_vectors_from_another_embedder_are_not_used(store):
    embed_pending(store, FakeEmbedder(), "ipv6")

    class OtherEmbedder(FakeEmbedder):
        name = "other"

    other = OtherEmbedder()
    keyword = [c.chunk_id for c in keyword_chunks(store, PARAPHRASE, "ipv6", 5)]
    assert [c.chunk_id for c in search_passages(store, other, PARAPHRASE, "ipv6")] == keyword
    assert search_passages(store, FakeEmbedder(), PARAPHRASE, "ipv6")[0].chunk_id == "x#1"


@pytest.mark.parametrize("query", ["§4.6.3", '"dead reckoning"', "PDU OR entity", "-", "", "a:b(c)"])
def test_search_handles_punctuation(store, query):
    assert isinstance(search_passages(store, HashEmbedder(), query, "ipv6"), list)


def test_search_falls_back_to_keywords_when_embedder_fails(store):
    embed_pending(store, FakeEmbedder(), "ipv6")
    expected = keyword_chunks(store, "quartz lattice", "ipv6", 5)
    assert search_passages(store, FailingEmbedder(), "quartz lattice", "ipv6") == expected


def test_search_catches_database_errors(store, monkeypatch):
    embed_pending(store, FakeEmbedder(), "ipv6")

    def boom(*_args, **_kwargs):
        raise psycopg.errors.InternalError("index is broken")

    monkeypatch.setattr(store, "nearest_chunks", boom)
    expected = keyword_chunks(store, "quartz lattice", "ipv6", 5)
    assert search_passages(store, FakeEmbedder(), "quartz lattice", "ipv6") == expected


def test_exact_ids_rank_first(make_store):
    store = make_store()
    store.replace_chunks(
        "ipv6",
        [
            Chunk("ipv6", "a#1", "a", 1, 0, 1, "Hop limit hop limit hop limit appear often here."),
            Chunk("ipv6", "b#1", "b", 1, 0, 1, "See section 4.6.3 about the limit."),
        ],
    )
    assert keyword_chunks(store, "4.6.3 hop limit", "ipv6", 5)[0].chunk_id == "a#1"
    assert keyword_chunks(store, "section 4.6.3", "ipv6", 5)[0].chunk_id == "b#1"


def test_numeric_pages_tie_break_numerically(make_store):
    store = make_store()
    store.replace_spec_pages([(9, "invented gizmo text"), (10, "invented gizmo text")], "dis")
    assert [p for p, _ in store.search_spec("gizmo", 5, "dis")] == [9, 10]


def test_hnsw_matches_exact_search(store):
    rng = random.Random(7)
    words = [f"w{i}" for i in range(60)]
    store.replace_chunks(
        "ipv6",
        [Chunk("ipv6", f"p#{i}", "p", i, 0, 1, " ".join(rng.sample(words, 12))) for i in range(1, 301)],
    )
    embedder = HashEmbedder()
    embed_pending(store, embedder, "ipv6")
    query = embedder.embed([" ".join(rng.sample(words, 12))])[0]
    embed_pending(store, FakeEmbedder(), "ipv6")  # a second model, so the model filter discards rows
    select = (
        "WITH near AS MATERIALIZED (SELECT chunk_id, embedding OPERATOR(extensions.<=>) %s::extensions.vector AS dist "
        "FROM chunk_embeddings WHERE corpus = 'ipv6' AND model = 'hash' ORDER BY dist LIMIT 20) "
        'SELECT chunk_id FROM near ORDER BY dist, chunk_id COLLATE "C" LIMIT 5'
    )
    args = (_vector_text(query),)
    with store._pool.connection() as conn:  # DDL here is rolled back below
        conn.row_factory = dict_row
        conn.execute("ANALYZE chunk_embeddings")
        # The primary key would win the plan at 300 rows, so take it away to leave HNSW as the only index.
        conn.execute("ALTER TABLE chunk_embeddings DROP CONSTRAINT chunk_embeddings_pkey")
        conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
        conn.execute("SET LOCAL enable_seqscan = off")
        conn.execute("SET LOCAL enable_bitmapscan = off")
        plan = "\n".join(r["QUERY PLAN"] for r in conn.execute("EXPLAIN " + select, args).fetchall())
        assert "chunk_embeddings_hnsw" in plan
        indexed = [r["chunk_id"] for r in conn.execute(select, args).fetchall()]
        conn.rollback()
    with store._tx() as conn:
        conn.execute("SET LOCAL enable_indexscan = off")
        conn.execute("SET LOCAL enable_bitmapscan = off")
        exact = [r["chunk_id"] for r in conn.execute(select, args).fetchall()]
    assert indexed == exact
    assert [c.chunk_id for c in store.nearest_chunks("ipv6", query, 5, model="hash")] == exact


def test_nearest_filters_model(store):
    embed_pending(store, FakeEmbedder(), "ipv6")
    query = [1.0, 0.0, 0.0] + [0.0] * (EMBED_DIM - 3)
    assert store.nearest_chunks("ipv6", query, 5, model="fake")
    assert store.nearest_chunks("ipv6", query, 5, model="hash") == []


def test_stale_vector_not_published(store):
    pending = store.pending_embeddings("ipv6", "fake")
    key, _, old_hash = pending[0]
    store.replace_chunks("ipv6", [Chunk("ipv6", key, "x", 1, 0, 1, "Entirely new invented words.")])
    assert store.publish_embeddings("ipv6", "fake", [(key, old_hash, FakeEmbedder().embed(["q"])[0])]) == 0
    assert store.vector_count("ipv6") == 0


def test_worker_reports_status_and_wakes(store):
    worker = EmbeddingWorker(store, HashEmbedder(), ("ipv6",), interval_s=3600)
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while worker.status()["ipv6"] != "ready" and time.monotonic() < deadline:
            time.sleep(0.05)
        assert worker.status()["ipv6"] == "ready"
        store.replace_chunks("ipv6", [Chunk("ipv6", "y#1", "y", 1, 0, 1, "A new invented passage.")])
        worker.wake()
        deadline = time.monotonic() + 5
        while store.vector_count("ipv6") < 1 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert store.vector_count("ipv6", "hash") == 1
    finally:
        worker.stop()


def test_worker_marks_a_failing_embedder_failed(store):
    worker = EmbeddingWorker(store, FailingEmbedder(), ("ipv6",), interval_s=3600)
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while worker.status()["ipv6"] != "failed" and time.monotonic() < deadline:
            time.sleep(0.05)
        assert worker.status()["ipv6"] == "failed"
    finally:
        worker.stop()


def test_worker_logs_one_traceback_per_failure_streak(store, caplog):
    worker = EmbeddingWorker(store, FailingEmbedder(), ("ipv6",), interval_s=3600)
    with caplog.at_level("WARNING", logger="janett_ai.core.embeddings"):
        for _ in range(3):
            worker._pass("ipv6")
        worker._embedder = HashEmbedder()
        worker._pass("ipv6")
        worker._embedder = FailingEmbedder()
        store.replace_chunks("ipv6", [Chunk("ipv6", "z#1", "z", 1, 0, 1, "Another invented passage.")])
        worker._pass("ipv6")
    records = [r for r in caplog.records if "embed the ipv6" in r.getMessage()]
    assert [r.exc_info is not None for r in records] == [True, False, False, True]
    assert records[1].getMessage().startswith("still can't embed the ipv6 passages (")
    assert worker.status()["ipv6"] == "failed"


STANDARD_KEYS = {
    "requirement_id", "revision", "level", "status", "context", "text", "pdu_types", "fields", "not_checkable"
}  # fmt: skip


def _standard(rid, text, level="shall", status="approved", revision=1):
    return StandardRequirement(requirement_id=rid, revision=revision, text=text, level=level, status=status)


@pytest.fixture
def standard_store(store):
    store.upsert_standard_requirements(
        [
            _standard("S-1", "The amber gauge reports quartz drift."),
            _standard("S-2", "The amber gauge may report quartz drift twice.", level="may", status="draft"),
            _standard("S-3", "A copper valve closes under quartz load.", level="should"),
            _standard("S-3", "A copper valve closes under heavy quartz load.", level="should", revision=2),
            _standard("S-4", "Unrelated invented sentence about marble."),
            _standard("S-5", "Another invented sentence about granite."),
            _standard("S-6", "A third invented sentence about basalt."),
        ]
    )
    return store


def test_search_standard_filters_level_and_status(standard_store):
    embedder = HashEmbedder()
    embed_pending(standard_store, embedder, "standard")
    for emb in (None, embedder):
        everything = search_standard(standard_store, emb, "amber quartz")
        assert {r["requirement_id"] for r in everything} >= {"S-1", "S-2"}
        assert set(everything[0]) == STANDARD_KEYS
        assert {r["requirement_id"] for r in search_standard(standard_store, emb, "amber quartz", level="may")} == {
            "S-2"
        }
        shall = search_standard(standard_store, emb, "amber quartz", level="shall", status="approved")
        assert {r["requirement_id"] for r in shall} <= {"S-1", "S-4", "S-5", "S-6"}
        assert "S-2" not in {r["requirement_id"] for r in shall}
        drafts = search_standard(standard_store, emb, "amber quartz", status="draft")
        assert [r["requirement_id"] for r in drafts] == ["S-2"]


def test_search_standard_uses_only_the_current_revision(standard_store):
    rows = search_standard(standard_store, None, "copper valve")
    assert [(r["requirement_id"], r["revision"]) for r in rows] == [("S-3", 2)]


def test_search_standard_keyword_only_without_vectors(standard_store):
    expected = ["S-1", "S-2"]
    assert [r["requirement_id"] for r in search_standard(standard_store, None, "amber gauge")][:2] == expected
    # An embedder with nothing embedded yet behaves the same, and an exact ID ranks first.
    assert [r["requirement_id"] for r in search_standard(standard_store, HashEmbedder(), "amber gauge")][:2] == expected
    assert search_standard(standard_store, HashEmbedder(), "S-4")[0]["requirement_id"] == "S-4"
    assert search_standard(standard_store, None, "   ") == []


def test_search_standard_falls_back_when_embedding_fails(standard_store):
    embed_pending(standard_store, HashEmbedder(), "standard")
    expected = search_standard(standard_store, None, "amber gauge")
    failing = FailingEmbedder()
    failing.name = "hash"  # has vectors for this model name, so the query embedding is what fails
    assert search_standard(standard_store, failing, "amber gauge") == expected


def test_search_standard_hybrid_ranks_by_meaning_too(standard_store):
    embedder = HashEmbedder()
    embed_pending(standard_store, embedder, "standard")
    found = search_standard(standard_store, embedder, "granite sentence", k=3)
    assert found[0]["requirement_id"] == "S-5"
    assert len(found) <= 3


def test_related_returns_five(standard_store):
    embedder = HashEmbedder()
    embed_pending(standard_store, embedder, "standard")
    req = Requirement(
        id="UC9.9",
        group=9,
        title="Amber gauge",
        text="Reports quartz drift.",
        drafting="now",
        fields=[],
        hello_world=None,
    )
    related = related_standard(standard_store, embedder, req)
    assert len(related) == 5
    assert related[0]["requirement_id"] in {"S-1", "S-2"}
    assert set(related[0]) == STANDARD_KEYS
    assert len({r["requirement_id"] for r in related}) == 5  # one row per requirement
    assert related_standard(standard_store, None, req) == []
    assert related_standard(standard_store, FailingEmbedder(), req) == []


def test_related_is_empty_for_an_ipv6_requirement(standard_store):
    embedder = HashEmbedder()
    embed_pending(standard_store, embedder, "standard")
    req = Requirement(
        id="IP9.9",
        group=9,
        title="Amber gauge",
        text="Reports quartz drift.",
        drafting="now",
        fields=[],
        hello_world=None,
        protocol="ipv6",
    )
    assert related_standard(standard_store, embedder, req) == []
