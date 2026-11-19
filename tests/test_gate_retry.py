"""Retrying a request the agentic-os GPU gate refused (D88)."""

import httpx
import pytest

from janett_ai import gate_retry
from janett_ai.core.embeddings import OllamaEmbedder
from janett_ai.core.provider import ProviderError
from janett_ai.llm import OllamaChat


class Clock:
    def __init__(self):
        self.t = 0.0
        self.slept: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.t += s


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(gate_retry, "_now", c.now)
    monkeypatch.setattr(gate_retry, "_sleep", c.sleep)
    monkeypatch.setattr(gate_retry, "_jitter", lambda: 0.5)  # 10 percent added
    return c


def refused(after: str | None = "60"):
    headers = {"retry-after": after} if after is not None else {}
    return httpx.Response(503, headers=headers, json={"error": "GPU at 68C: too hot to load a model (limit 65C)"})


def script(*responses):
    it = iter(responses)
    calls = []

    def send():
        calls.append(1)
        return next(it)

    return send, calls


def test_waits_the_full_retry_after_plus_jitter_then_succeeds(clock):
    send, calls = script(refused("60"), httpx.Response(200, json={}))
    r = gate_retry.send_with_gate_retry(send)
    assert r.status_code == 200
    assert len(calls) == 2
    assert clock.slept == [pytest.approx(66.0)]  # never less than Retry-After


def test_stops_when_the_next_wait_would_pass_the_budget(clock):
    send, calls = script(refused("60"), refused("60"), httpx.Response(200, json={}))
    r = gate_retry.send_with_gate_retry(send)
    assert r.status_code == 503  # 66 s, then another 66 s would pass 90 s
    assert len(calls) == 2


def test_three_attempts_at_most_and_a_missing_header_waits_5_seconds(clock):
    send, calls = script(refused(None), refused(None), refused(None), httpx.Response(200, json={}))
    r = gate_retry.send_with_gate_retry(send)
    assert r.status_code == 503
    assert len(calls) == 3
    assert clock.slept == [pytest.approx(5.5), pytest.approx(5.5)]


def test_other_statuses_are_not_retried(clock):
    for status in (200, 400, 403, 500, 502):
        send, calls = script(httpx.Response(status, json={}))
        assert gate_retry.send_with_gate_retry(send).status_code == status
        assert len(calls) == 1
    assert clock.slept == []


def test_an_unreadable_retry_after_waits_5_seconds(clock):
    send, _ = script(refused("Wed, 21 Oct 2026 07:28:00 GMT"), httpx.Response(200, json={}))
    gate_retry.send_with_gate_retry(send)
    assert clock.slept == [pytest.approx(5.5)]


def test_the_embedder_rides_out_one_heat_refusal(clock):
    replies = iter([refused("60"), httpx.Response(200, json={"embeddings": [[0.1, 0.2]]})])
    e = OllamaEmbedder("bge-m3", "http://ollama.test", transport=httpx.MockTransport(lambda r: next(replies)))
    assert e.embed(["a"]) == [[0.1, 0.2]]


def test_a_small_lane_chat_retries_and_a_big_one_does_not(clock):
    ok = httpx.Response(200, json={"message": {"content": "hi"}})
    small = iter([refused("60"), ok])
    chat = OllamaChat("ornith-1.5:9b", "http://ollama:11434", transport=httpx.MockTransport(lambda r: next(small)))
    assert chat.chat("sys", [{"role": "user", "content": "x"}], [], False).text == "hi"
    big_calls = []

    def big_handler(r):
        big_calls.append(1)
        return refused("60")

    big = OllamaChat("ornith-1.5:35b-32k", "http://ollama:11434", transport=httpx.MockTransport(big_handler))
    with pytest.raises(ProviderError):
        big.chat("sys", [{"role": "user", "content": "x"}], [], False)
    assert len(big_calls) == 1
