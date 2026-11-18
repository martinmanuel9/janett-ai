import json
import math

import httpx
import pytest

from janett_ai.core.chunks import Chunk
from janett_ai.core.embeddings import (
    EmbeddingError,
    HashEmbedder,
    OllamaEmbedder,
    embed_pending,
    embedder_from_env,
)
from janett_ai.core.store import EMBED_DIM


class CountingEmbedder:
    dimension = EMBED_DIM

    def __init__(self, name="count"):
        self.name = name
        self.texts = 0

    def embed(self, texts):
        self.texts += len(texts)
        return [[float(len(t) % 7), 1.0, 0.0, 0.5] + [0.0] * (EMBED_DIM - 4) for t in texts]


def _chunks(n):
    return [Chunk("ipv6", f"8200 §{i}#1", f"8200 §{i}", 1, 0, 10, f"invented passage number {i}") for i in range(n)]


def test_hash_embedder_is_deterministic_and_normalized():
    e = HashEmbedder()
    a, b = e.embed(["Hop limit decrements", "hop LIMIT decrements"])
    assert a == b
    assert len(a) == e.dimension == EMBED_DIM
    assert math.isclose(math.sqrt(sum(x * x for x in a)), 1.0)
    assert e.embed(["something else entirely"])[0] != a
    assert e.name == "hash"


def test_embed_pending_skips_current_vectors_and_adds_a_second_model(store):
    store.replace_chunks("ipv6", _chunks(40))
    first = CountingEmbedder()
    assert embed_pending(store, first, "ipv6") == 40
    assert first.texts == 40
    assert store.vector_count("ipv6") == store.chunk_count("ipv6") == 40
    assert embed_pending(store, first, "ipv6") == 0
    assert first.texts == 40
    second = CountingEmbedder("other")
    assert embed_pending(store, second, "ipv6") == 40
    assert store.vector_count("ipv6", "count") == store.vector_count("ipv6", "other") == 40


def test_replace_chunks_invalidates_vectors(store):
    store.replace_chunks("ipv6", _chunks(3))
    embed_pending(store, CountingEmbedder(), "ipv6")
    store.replace_chunks("ipv6", _chunks(2))
    assert store.vector_count("ipv6") == 0
    assert len(store.pending_embeddings("ipv6", "count")) == 2


def test_models_keep_separate_vectors(store):
    store.replace_chunks("ipv6", _chunks(3))
    embed_pending(store, CountingEmbedder(), "ipv6")
    embed_pending(store, HashEmbedder(), "ipv6")
    query = [1.0] + [0.0] * (EMBED_DIM - 1)
    assert len(store.nearest_chunks("ipv6", query, 2, model="hash")) == 2
    assert len(store.nearest_chunks("ipv6", query, 2, model="count")) == 2
    assert store.nearest_chunks("ipv6", query, 2, model="absent") == []


def test_pending_embeddings_refuses_an_unknown_corpus(store):
    with pytest.raises(ValueError, match="nonesuch"):
        store.pending_embeddings("nonesuch", "hash")


def test_another_dimension_is_refused(store):
    store.replace_chunks("ipv6", _chunks(3))
    with pytest.raises(ValueError, match="small-model has 16 dimensions"):
        store.replace_vectors("ipv6", 16, [("8200 §0#1", [0.0] * 16)], model="small-model")
    assert store.vector_count("ipv6") == 0


def test_ollama_embedder_posts_json():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        seen["type"] = request.headers["content-type"]
        return httpx.Response(200, json={"embeddings": [[0.1, 0.2], [0.3, 0.4]]})

    e = OllamaEmbedder("bge-m3", "http://ollama.test", transport=httpx.MockTransport(handler))
    assert e.embed(["a", "b"]) == [[0.1, 0.2], [0.3, 0.4]]
    assert seen["path"] == "/api/embed"
    assert seen["body"] == {"model": "bge-m3", "input": ["a", "b"]}
    assert seen["type"] == "application/json"
    assert e.name == "bge-m3"
    assert e.dimension == 2


def test_ollama_embedder_raises_embedding_error():
    down = OllamaEmbedder(
        "bge-m3", "http://ollama.test", transport=httpx.MockTransport(lambda r: httpx.Response(500, text="boom"))
    )
    with pytest.raises(EmbeddingError):
        down.embed(["a"])
    refused = OllamaEmbedder("bge-m3", "http://127.0.0.1:9")
    with pytest.raises(EmbeddingError):
        refused.embed(["a"])


def test_embedder_from_env():
    assert isinstance(embedder_from_env({"JANETT_EMBED_MODEL": "hash"}), HashEmbedder)
    e = embedder_from_env({"JANETT_OLLAMA_HOST": "http://h:1"})
    assert isinstance(e, OllamaEmbedder)
    assert e.name == "bge-m3"
