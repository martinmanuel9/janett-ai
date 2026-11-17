import pytest
from fastapi.testclient import TestClient

from janett_ai.api.app import create_app
from janett_ai.core.chunks import Chunk, keyword_chunks
from janett_ai.core.embeddings import EmbeddingError, HashEmbedder, OllamaEmbedder, embed_corpus
from janett_ai.core.provider import FakeProvider
from janett_ai.core.search import search_passages
from janett_ai.core.store import Store

TARGET = "The quartz lattice resists drift under load."
PARAPHRASE = "how steady crystal grids behave"


class FakeEmbedder:
    name = "fake"
    dimension = 3

    def embed(self, texts):
        out = []
        for t in texts:
            if t in (TARGET, PARAPHRASE):
                out.append([1.0, 0.0, 0.0])
            else:
                out.append([0.0, 1.0, 0.0])
        return out


class FailingEmbedder(FakeEmbedder):
    def embed(self, texts):
        raise EmbeddingError("down")


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    s.replace_chunks(
        "ipv6",
        [
            Chunk("ipv6", "x#1", "x", 1, 0, 1, TARGET),
            Chunk("ipv6", "x#2", "x", 2, 0, 1, "Amber fields are unrelated to this question."),
            Chunk("ipv6", "x#3", "x", 3, 0, 1, "Another invented passage with other words."),
        ],
    )
    yield s
    s.close()


def test_hybrid_finds_a_paraphrase_that_keyword_search_misses(store):
    embedder = FakeEmbedder()
    embed_corpus(store, embedder, "ipv6")
    assert "x#1" not in [c.chunk_id for c in keyword_chunks(store, PARAPHRASE, "ipv6", 5)]
    found = search_passages(store, embedder, PARAPHRASE, "ipv6")
    assert found[0].chunk_id == "x#1"


def test_hybrid_ranks_a_chunk_found_by_both_sides_first(store):
    embedder = HashEmbedder()
    embed_corpus(store, embedder, "ipv6")
    found = search_passages(store, embedder, "quartz lattice drift", "ipv6", k=2)
    assert found[0].chunk_id == "x#1"
    assert len(found) <= 2


def test_search_falls_back_to_keywords_when_embedding_fails(store):
    embed_corpus(store, FakeEmbedder(), "ipv6")
    expected = keyword_chunks(store, "quartz lattice", "ipv6", 5)
    assert expected
    assert search_passages(store, FailingEmbedder(), "quartz lattice", "ipv6") == expected


def test_search_falls_back_when_no_embedder_or_no_vectors(store):
    expected = keyword_chunks(store, "quartz", "ipv6", 5)
    assert search_passages(store, None, "quartz", "ipv6") == expected
    assert search_passages(store, FakeEmbedder(), "quartz", "ipv6") == expected  # nothing embedded yet


def test_search_falls_back_when_vectors_are_unavailable(store):
    embed_corpus(store, FakeEmbedder(), "ipv6")
    store.vectors_available = False
    assert search_passages(store, FakeEmbedder(), "quartz", "ipv6") == keyword_chunks(store, "quartz", "ipv6", 5)


def test_app_starts_when_ollama_is_down(tmp_path):
    store = Store(tmp_path / "app.db")
    embedder = OllamaEmbedder("bge-m3", "http://127.0.0.1:9")
    app = create_app(store, FakeProvider([]), "secret", set(), embedder=embedder)
    with TestClient(app, headers={"X-API-Key": "secret"}) as client:
        assert client.get("/health").status_code == 200
    assert search_passages(store, embedder, "hop limit decremented", "ipv6")
    store.close()


def test_vectors_from_another_embedder_are_not_used(store):
    embed_corpus(store, FakeEmbedder(), "ipv6")

    class OtherEmbedder(FakeEmbedder):
        name = "other"

    other = OtherEmbedder()
    keyword = [c.chunk_id for c in keyword_chunks(store, PARAPHRASE, "ipv6", 5)]
    assert [c.chunk_id for c in search_passages(store, other, PARAPHRASE, "ipv6")] == keyword
    assert search_passages(store, FakeEmbedder(), PARAPHRASE, "ipv6")[0].chunk_id == "x#1"
