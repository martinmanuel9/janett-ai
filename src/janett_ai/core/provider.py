"""Provider interface for LLM calls. SDK-free: adapters live in janett_ai.llm."""

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

# What a provider returns as the turn's text when the model's tool call wasn't valid JSON.
BAD_TOOL_CALL_TEXT = "(The tool call wasn't valid JSON.)"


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


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict | str


@dataclass(frozen=True)
class ChatTurn:
    text: str = ""
    thinking: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


class ChatProvider(Protocol):
    """Multi-turn chat with tools. Messages are neutral dicts with role user, assistant, or tool.

    Raises ProviderError on any transport or model failure.
    """

    name: str

    def chat(self, system: str, messages: list[dict], tools: list[ToolSpec], think: bool) -> ChatTurn: ...


class FakeChatProvider:
    """Returns or raises canned turns in order and records each call."""

    name = "fake:fake"

    def __init__(self, turns: list[ChatTurn | Exception]):
        self._turns = list(turns)
        self.calls: list[tuple[str, list[dict], list[str], bool]] = []

    def chat(self, system: str, messages: list[dict], tools: list[ToolSpec], think: bool) -> ChatTurn:
        self.calls.append((system, [dict(m) for m in messages], [t.name for t in tools], think))
        if not self._turns:
            raise ProviderError(raw="", message="FakeChatProvider has no turns left")
        turn = self._turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return turn
