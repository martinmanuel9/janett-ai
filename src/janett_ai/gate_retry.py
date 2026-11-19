"""Retrying a request the agentic-os GPU gate refused (D88).

The gate answers 503 with a `Retry-After` hint when it can't run a model yet: the GPU is too hot to load
one, ComfyUI has it, or another model is changing hands. A caller that gives up at once loses the request
(search fell back to keywords three times on 2026-11-18). This waits the full hint, plus up to 20
percent, and retries, within one budget. Other statuses and transport errors are not retried.
"""

import random
import time
from collections.abc import Callable

import httpx

BUDGET_S = 90.0  # from the first attempt to the start of the last
ATTEMPTS = 3
DEFAULT_WAIT_S = 5.0  # when the refusal carries no readable Retry-After
JITTER = 0.2

# Replaced in tests.
_now = time.monotonic
_sleep = time.sleep
_jitter = random.random


def _retry_after(response: httpx.Response) -> float:
    try:
        return max(0.0, float(response.headers.get("retry-after", "")))
    except ValueError:
        return DEFAULT_WAIT_S


def send_with_gate_retry(send: Callable[[], httpx.Response]) -> httpx.Response:
    """Sends, and on a 503 waits and sends again, at most `ATTEMPTS` times within `BUDGET_S`."""
    start = _now()
    for attempt in range(1, ATTEMPTS + 1):
        response = send()
        if response.status_code != 503 or attempt == ATTEMPTS:
            return response
        wait = _retry_after(response) * (1 + JITTER * _jitter())
        if _now() - start + wait > BUDGET_S:
            return response
        _sleep(wait)
    return response  # unreachable: the loop returns on its last attempt
