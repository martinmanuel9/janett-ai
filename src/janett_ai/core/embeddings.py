"""Embed spec passages with a local model so that search can match meaning as well as keywords."""

import hashlib
import math
import os
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Protocol

import httpx

from janett_ai.llm import DEFAULT_OLLAMA_HOST

if TYPE_CHECKING:
    from janett_ai.core.store import Store

DEFAULT_EMBED_MODEL = "bge-m3"
BATCH_SIZE = 32


class EmbeddingError(Exception):
    """Raised when an embedder can't produce vectors, such as when Ollama is down."""


class Embedder(Protocol):
    """Turns texts into vectors. `dimension` is None until the first call when the model decides it."""

    name: str
    dimension: int | None

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Returns one vector per text. Raises `EmbeddingError` on failure."""
        ...


class HashEmbedder:
    """Offline embedder for tests and demos. It hashes lowercase words into a normalized bag-of-words vector."""

    name = "hash"

    def __init__(self, dimension: int = 1024) -> None:
        self.dimension = dimension

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            vector[int.from_bytes(hashlib.sha256(word.encode()).digest()[:8], "big") % self.dimension] += 1.0
        norm = math.sqrt(sum(x * x for x in vector))
        return [x / norm for x in vector] if norm else vector


class OllamaEmbedder:
    """Embeds through the Ollama `/api/embed` endpoint. `transport` lets tests replace the network."""

    def __init__(self, model: str, host: str, transport: httpx.BaseTransport | None = None) -> None:
        self.name = model
        self.dimension: int | None = None
        self._url = f"{host.rstrip('/')}/api/embed"
        self._client = httpx.Client(timeout=120, transport=transport)

    def embed(self, texts: list[str]) -> list[list[float]]:
        try:
            response = self._client.post(
                self._url,
                headers={"Content-Type": "application/json"},
                json={"model": self.name, "input": texts},
            )
            response.raise_for_status()
            vectors = response.json()["embeddings"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise EmbeddingError(f"Ollama could not embed with {self.name}: {exc}") from exc
        if len(vectors) != len(texts):
            raise EmbeddingError(f"Ollama returned {len(vectors)} vectors for {len(texts)} texts")
        if vectors:
            self.dimension = len(vectors[0])
        return vectors


def embedder_from_env(env: Mapping[str, str] = os.environ) -> Embedder:
    """Builds the embedder that `JANETT_EMBED_MODEL` names. The value `hash` selects the offline embedder."""
    model = env.get("JANETT_EMBED_MODEL") or DEFAULT_EMBED_MODEL
    if model == "hash":
        return HashEmbedder()
    return OllamaEmbedder(model, env.get("JANETT_OLLAMA_HOST") or DEFAULT_OLLAMA_HOST)


def embed_corpus(store: "Store", embedder: Embedder, corpus: str) -> int:
    """Embeds every passage of `corpus` and returns how many it embedded.

    Returns 0 without embedding when the stored vectors already match the model, the dimension, and the passages.
    """
    chunks = store.corpus_chunks(corpus)
    if not chunks:
        return 0
    if embedder.dimension is None:
        embedder.embed([chunks[0].text])  # learns the dimension from the model
    dim = embedder.dimension
    digest = hashlib.sha256("\n".join(f"{c.chunk_id}\t{c.text}" for c in chunks).encode()).hexdigest()
    marker = f"{embedder.name}:{dim}:{digest}"
    key = f"vec:{corpus}"
    if store.get_meta(key) == marker and store.vector_count(corpus) == len(chunks):
        return 0
    rows: list[tuple[str, list[float]]] = []
    for i in range(0, len(chunks), BATCH_SIZE):
        batch = chunks[i : i + BATCH_SIZE]
        rows.extend(zip((c.chunk_id for c in batch), embedder.embed([c.text for c in batch]), strict=True))
    store.replace_vectors(corpus, dim, rows, model=embedder.name)
    store.set_meta(key, marker)
    return len(rows)
