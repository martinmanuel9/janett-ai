"""Embed spec passages with a local model so that search can match meaning as well as keywords."""

import hashlib
import logging
import math
import os
import re
import threading
from collections.abc import Mapping
from typing import TYPE_CHECKING, Protocol

import httpx

from janett_ai.gate_retry import send_with_gate_retry
from janett_ai.llm import DEFAULT_OLLAMA_HOST

if TYPE_CHECKING:
    from janett_ai.core.store import Store

_log = logging.getLogger(__name__)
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
            response = send_with_gate_retry(
                lambda: self._client.post(
                    self._url,
                    headers={"Content-Type": "application/json"},
                    json={"model": self.name, "input": texts},
                )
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


def embed_pending(store: "Store", embedder: Embedder, corpus: str, *, stop: threading.Event | None = None) -> int:
    """Embeds the passages of `corpus` that lack a current `embedder.name` vector and returns how many it stored.

    Works in batches, so an interruption keeps what is done. Stops early when `stop` is set.
    """
    total = 0
    while not (stop and stop.is_set()):
        batch = store.pending_embeddings(corpus, embedder.name, BATCH_SIZE)
        if not batch:
            break
        vectors = embedder.embed([text for _, text, _ in batch])
        total += store.publish_embeddings(
            corpus, embedder.name, [(key, digest, v) for (key, _, digest), v in zip(batch, vectors, strict=True)]
        )
    return total


class EmbeddingWorker:
    """Keeps passage vectors current in a background thread.

    It runs one pass at `start()`, then again every `interval_s` seconds and whenever `wake()` is called.
    A failing embedder marks its corpus `failed` and the next pass retries it. The first failure in a row logs a
    traceback; the ones after it log one line each, until a pass succeeds.
    """

    def __init__(
        self,
        store: "Store",
        embedder: Embedder,
        corpora: tuple[str, ...] = ("dis", "ipv6", "standard"),
        interval_s: float = 60,
    ) -> None:
        self._store = store
        self._embedder = embedder
        self._corpora = tuple(c for c in corpora if c in store.embedding_corpora())
        self._interval_s = interval_s
        self._status = dict.fromkeys(self._corpora, "indexing")
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._failing: set[str] = set()  # corpora whose last pass failed; only the worker thread touches it

    def start(self) -> None:
        """Starts the thread. Does nothing when it already runs."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="embedding-worker", daemon=True)
        self._thread.start()

    def wake(self) -> None:
        """Asks for a pass now, such as after new passages arrive."""
        self._wake.set()

    def stop(self, timeout_s: float = 5) -> None:
        """Stops the thread after its current batch and waits up to `timeout_s` seconds for it."""
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout_s)

    def status(self) -> dict[str, str]:
        """Returns each corpus's state: `indexing` (no passages yet), `embedding`, `ready`, or `failed`."""
        with self._lock:
            return dict(self._status)

    def _set(self, corpus: str, state: str) -> None:
        with self._lock:
            self._status[corpus] = state

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()  # a wake() during the pass makes the next wait return at once
            for corpus in self._corpora:
                self._pass(corpus)
            if self._stop.is_set():
                break  # stop() may have set the wake that the clear above erased
            self._wake.wait(self._interval_s)

    def _pass(self, corpus: str) -> None:
        try:
            if not self._store.chunk_count(corpus):
                self._set(corpus, "indexing")
                self._failing.discard(corpus)
                return
            if self._store.pending_embeddings(corpus, self._embedder.name, 1):
                self._set(corpus, "embedding")
                embed_pending(self._store, self._embedder, corpus, stop=self._stop)
            if not self._stop.is_set():
                self._set(corpus, "ready")
            self._failing.discard(corpus)
        except Exception as exc:  # noqa: BLE001 - a down embedder or database must not kill the worker
            if corpus in self._failing:
                _log.warning(
                    "still can't embed the %s passages (%s); search uses keywords only", corpus, type(exc).__name__
                )
            else:
                _log.warning("could not embed the %s passages; search uses keywords only", corpus, exc_info=True)
                self._failing.add(corpus)
            self._set(corpus, "failed")
