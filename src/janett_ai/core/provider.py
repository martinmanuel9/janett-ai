"""Provider interface for LLM calls. SDK-free: adapters live in janett_ai.llm."""

from typing import Protocol, runtime_checkable


class ProviderError(Exception):
    """The model call failed or returned unusable output. The raw text is kept on `.raw`."""

    def __init__(self, raw: str = "", message: str = "model returned unusable output"):
        super().__init__(message)
        self.raw = raw


@runtime_checkable
class Provider(Protocol):
    name: str

    def complete_json(self, system: str, user: str, schema: dict) -> dict: ...


class FakeProvider:
    """Returns canned responses in order and records each call as (system, user)."""

    name = "fake:fake"

    def __init__(self, responses: list[dict | str]):
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        self.calls.append((system, user))
        if not self._responses:
            raise ProviderError(raw="", message="FakeProvider has no responses left")
        response = self._responses.pop(0)
        if isinstance(response, str):
            raise ProviderError(raw=response)
        return response
