"""LLM provider adapters (Claude, OpenAI, Ollama). The only module that imports the vendor SDKs."""

import json
import os
from collections.abc import Mapping

import anthropic
import httpx
import openai

from janett_ai.core.provider import (
    BAD_TOOL_CALL_TEXT,
    ChatProvider,
    ChatTurn,
    Provider,
    ProviderError,
    ToolCall,
    ToolSpec,
)
from janett_ai.gate_retry import send_with_gate_retry
from janett_ai.testing import ScriptedChat

DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5-5"
DEFAULT_OLLAMA_URL = "http://host.docker.internal:11434/v1"
DEFAULT_OLLAMA_HOST = "http://host.docker.internal:11434"
DEFAULT_OLLAMA_MODEL = "ornith-1.5:35b-32k"
DEFAULT_CONTEXT_TOKENS = 8192
# Models the agentic-os GPU gate calibrates in its small lane (contracts/gate/models.json there), so they run beside a
# big model. Only these are kept loaded as a critic (D83): keeping a big one loaded would make the gate swap models.
SMALL_LANE_MODELS = frozenset({"ornith-1.5:9b"})
# Local variants that `ollama pull` can't fetch: each is a base model with a larger context window.
# Ollama 0.34 ignores a per-request num_ctx, and Ornith 35B's own Modelfile pins 8192 tokens,
# which cuts off long agent runs.
_LOCAL_VARIANTS = {"ornith-1.5:35b-32k": ("ornith-1.5:35b", 32768)}
# Constraints that Anthropic structured outputs reject.
_UNSUPPORTED_KEYS = {
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
    "uniqueItems",
}


MAX_TOKENS = 16000


def _sdk_error(exc: Exception) -> ProviderError:
    """Wraps an SDK exception in a ProviderError whose message names the exception type."""
    return ProviderError(raw=str(exc), message=f"{type(exc).__name__}: {exc}")


def _for_structured_outputs(node):
    """Copy a JSON schema, forcing additionalProperties:false on objects and dropping unsupported constraints."""
    if isinstance(node, list):
        return [_for_structured_outputs(n) for n in node]
    if not isinstance(node, dict):
        return node
    out = {k: _for_structured_outputs(v) for k, v in node.items() if k not in _UNSUPPORTED_KEYS}
    if out.get("type") == "object" or "properties" in out:
        out["additionalProperties"] = False
    return out


class AnthropicProvider:
    def __init__(self, model: str):
        self.model = model
        self.name = f"anthropic:{model}"
        self.client = None  # built on the first call so the app starts without a key

    def _get_client(self):
        if self.client is None:
            if not os.environ.get("ANTHROPIC_API_KEY"):
                raise ProviderError(raw="ANTHROPIC_API_KEY is not set", message="ANTHROPIC_API_KEY is not set")
            self.client = anthropic.Anthropic()
        return self.client

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        try:
            response = self._get_client().messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config={"format": {"type": "json_schema", "schema": _for_structured_outputs(schema)}},
            )
        except ProviderError:
            raise
        except Exception as exc:
            raise _sdk_error(exc) from exc
        text = next((b.text for b in response.content if b.type == "text"), "")
        if response.stop_reason not in ("end_turn", "stop_sequence"):
            raise ProviderError(raw=f"stop_reason={response.stop_reason}: {text}")
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProviderError(raw=text) from exc
        if not isinstance(parsed, dict):
            raise ProviderError(raw=text)
        return parsed


class OpenAICompatProvider:
    def __init__(self, model: str, base_url: str | None = None, api_key: str | None = None, label: str = "openai"):
        self.model = model
        self.name = f"{label}:{model}"
        # Ollama ignores the key, but the SDK requires a non-empty one.
        self.client = openai.OpenAI(base_url=base_url, api_key=api_key or os.environ.get("OPENAI_API_KEY") or "unused")

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "response", "schema": schema, "strict": False},
                },
            )
            content = response.choices[0].message.content or ""
        except Exception as exc:
            raise _sdk_error(exc) from exc
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as exc:
            raise ProviderError(raw=content) from exc
        if not isinstance(parsed, dict):
            raise ProviderError(raw=content)
        return parsed


# How Ollama reports a tool call it can't parse: before 0.34, and from 0.34 with the llama-server runner.
_BAD_TOOL_CALL_ERRORS = ("error parsing tool call", "invalid tool call arguments")


class OllamaChat:
    """Chat with tools through Ollama's native /api/chat endpoint."""

    def __init__(self, model: str, host: str, timeout: float = 180, transport: httpx.BaseTransport | None = None):
        self.model = model
        # The window the model was built with: a local variant's, or the 8,192 tokens Ollama models are pinned to.
        self.context_tokens = _LOCAL_VARIANTS[model][1] if model in _LOCAL_VARIANTS else DEFAULT_CONTEXT_TOKENS
        self.small_lane = model in SMALL_LANE_MODELS
        self.host = host.rstrip("/")
        self.name = f"ollama:{model}"
        self.timeout = timeout
        self._transport = transport  # tests only

    @staticmethod
    def _wire_message(message: dict) -> dict:
        role = message["role"]
        if role == "tool":
            return {"role": "tool", "content": message["content"], "tool_name": message["name"]}
        if role == "assistant" and message.get("tool_calls"):
            calls = [{"function": {"name": c["name"], "arguments": c["arguments"]}} for c in message["tool_calls"]]
            return {"role": "assistant", "content": message.get("content", ""), "tool_calls": calls}
        return {"role": role, "content": message["content"]}

    def keep_warm(self) -> None:
        """Loads the model, or keeps it loaded, with a request that generates nothing (D83).

        A GPU gate unloads a model 30 seconds after its last request and won't load one while the GPU is hot, so a
        critic that waits for its turn is kept loaded this way. Raises `ProviderError` when Ollama refuses.
        """
        try:
            with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                response = client.post(f"{self.host}/api/generate", json={"model": self.model})
        except httpx.HTTPError as exc:
            raise ProviderError(raw=str(exc), message=f"Can't reach Ollama at {self.host}: {exc}") from exc
        if response.status_code != 200:
            raise ProviderError(
                raw=response.text, message=f"Ollama returned HTTP {response.status_code}: {response.text}"
            )

    def chat(self, system: str, messages: list[dict], tools: list[ToolSpec], think: bool) -> ChatTurn:
        body = {
            "model": self.model,
            "stream": False,
            "think": think,
            "messages": [{"role": "system", "content": system}, *map(self._wire_message, messages)],
        }
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {"name": t.name, "description": t.description, "parameters": t.parameters},
                }
                for t in tools
            ]
        try:
            with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                # A small-lane model waits out the gate's refusals; a big one does not, since its 503 usually
                # means another big model holds the GPU and the run's own timing handles that.
                response = (
                    send_with_gate_retry(lambda: client.post(f"{self.host}/api/chat", json=body))
                    if self.small_lane
                    else client.post(f"{self.host}/api/chat", json=body)
                )
        except httpx.TimeoutException as exc:
            raise ProviderError(
                raw=str(exc), message=f"Ollama at {self.host} timed out after {self.timeout:g}s"
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(raw=str(exc), message=f"Can't reach Ollama at {self.host}: {exc}") from exc
        if response.status_code == 404 and "model" in response.text:
            raise ProviderError(raw=response.text, message=_missing_model_message(self.model))
        if response.status_code == 500 and any(m in response.text for m in _BAD_TOOL_CALL_ERRORS):
            # Ollama couldn't parse the model's tool call. The loop's nudge asks the model to try again.
            return ChatTurn(text=BAD_TOOL_CALL_TEXT, thinking="", tool_calls=[])
        if response.status_code != 200:
            raise ProviderError(
                raw=response.text, message=f"Ollama returned HTTP {response.status_code}: {response.text[:200]}"
            )
        try:
            message = response.json()["message"]
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderError(raw=response.text) from exc
        try:
            calls = [_ollama_tool_call(i, c) for i, c in enumerate(_as_list(message.get("tool_calls")))]
        except (KeyError, TypeError, AttributeError) as exc:
            raise ProviderError(
                raw=response.text, message=f"Ollama returned a malformed tool call: {response.text[:200]}"
            ) from exc
        return ChatTurn(text=message.get("content") or "", thinking=message.get("thinking") or "", tool_calls=calls)


def _as_list(value: object) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise TypeError("tool_calls must be a list")
    return value


def _ollama_tool_call(i: int, call: dict) -> ToolCall:
    function = call["function"]
    name = function["name"]
    if not isinstance(name, str):
        raise TypeError("a tool call's name must be a string")
    return ToolCall(call.get("id") or f"call_{i}", name, function.get("arguments") or {})


class AnthropicChat:
    """Chat with tools through the Anthropic Messages API. Extended thinking is off in this slice."""

    def __init__(self, model: str):
        self.model = model
        self.name = f"anthropic:{model}"
        self.client = None  # built on the first call so the app starts without a key

    def _get_client(self):
        if self.client is None:
            if not os.environ.get("ANTHROPIC_API_KEY"):
                raise ProviderError(raw="ANTHROPIC_API_KEY is not set", message="ANTHROPIC_API_KEY is not set")
            self.client = anthropic.Anthropic()
        return self.client

    @staticmethod
    def _wire_messages(messages: list[dict]) -> list[dict]:
        out: list[dict] = []
        for m in messages:
            if m["role"] == "tool":
                block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}
                if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                    out[-1]["content"].append(block)
                else:
                    out.append({"role": "user", "content": [block]})
            elif m["role"] == "assistant" and m.get("tool_calls"):
                blocks = [{"type": "text", "text": m["content"]}] if m.get("content") else []
                blocks += [
                    {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["arguments"]}
                    for c in m["tool_calls"]
                ]
                out.append({"role": "assistant", "content": blocks})
            else:
                out.append({"role": m["role"], "content": m["content"]})
        return out

    def chat(self, system: str, messages: list[dict], tools: list[ToolSpec], think: bool) -> ChatTurn:
        kwargs = {}
        if tools:
            kwargs["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.parameters} for t in tools
            ]
        try:
            response = self._get_client().messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                messages=self._wire_messages(messages),
                **kwargs,
            )
        except ProviderError:
            raise
        except Exception as exc:
            raise _sdk_error(exc) from exc
        text = "".join(b.text for b in response.content if b.type == "text")
        calls = [ToolCall(b.id, b.name, b.input) for b in response.content if b.type == "tool_use"]
        return ChatTurn(text=text, thinking="", tool_calls=calls)


def _missing_model_message(model: str) -> str:
    if model in _LOCAL_VARIANTS:
        base, num_ctx = _LOCAL_VARIANTS[model]
        return (
            f"model {model} isn't available in Ollama; run: ollama pull {base}, then create {model}"
            f" from it with PARAMETER num_ctx {num_ctx} (see Models in the README)"
        )
    return f"model {model} isn't available in Ollama; run: ollama pull {model}"


_OLLAMA_MODELS = [
    ("ornith-1.5:35b-32k", "Ornith 1.5 35B, 32K context (local)"),
    ("ornith-1.5:35b", "Ornith 1.5 35B (local)"),
    ("ornith-1.5:9b", "Ornith 1.5 9B (local)"),
    ("qwen3.6:latest", "Qwen 3.6 36B (local)"),
]
_CLAUDE_MODEL = ("claude-sonnet-5-5", "Claude Sonnet 5.5 (cloud)")
SCRIPTED_MODEL = {"id": "scripted:demo", "label": "Scripted demo (no model)"}


def available_models(env: Mapping[str, str] = os.environ) -> list[dict]:
    """Models the chat UI can offer. Claude appears only when an API key is set.

    With `JANETT_SCRIPTED_MODEL=1`, the scripted demo comes first and is the default, for demos and browser tests.
    """
    scripted = env.get("JANETT_SCRIPTED_MODEL") == "1"
    models = [{**SCRIPTED_MODEL, "default": True}] if scripted else []
    models += [
        {"id": f"ollama:{model}", "label": label, "default": i == 0 and not scripted}
        for i, (model, label) in enumerate(_OLLAMA_MODELS)
    ]
    if env.get("ANTHROPIC_API_KEY"):
        models.append({"id": f"anthropic:{_CLAUDE_MODEL[0]}", "label": _CLAUDE_MODEL[1], "default": False})
    return models


OBSERVER_MODEL = "ollama:ornith-1.5:9b"


def default_observer(model_id: str) -> str:
    """Returns the observer model for a run of `model_id` (D84).

    Ornith 9B observes every Ollama run: the GPU gate runs it beside a big model, and its 8K context fits one packet's
    review. Other runs, such as the scripted demo and Claude, observe with their own model.
    """
    return OBSERVER_MODEL if model_id.startswith("ollama:") else model_id


def default_critic(model_id: str, env: Mapping[str, str] = os.environ) -> str | None:
    """Returns the critic model for a run of `model_id`, from another model family, or None when it isn't available.

    Ornith 9B criticizes the Ornith 35B models: the GPU gate runs it beside a big model, so a run never swaps big
    models and waits out the gate's rest (D82). Qwen criticizes Ornith 9B, and Ornith 35B with the 32K context
    criticizes any other model. The scripted demo criticizes itself.
    """
    model = model_id.split(":", 1)[-1]
    if model_id == SCRIPTED_MODEL["id"]:
        critic = SCRIPTED_MODEL["id"]
    elif model.startswith("ornith-1.5:35b"):
        critic = "ollama:ornith-1.5:9b"
    elif model.startswith("ornith"):
        critic = "ollama:qwen3.6:latest"
    else:
        critic = f"ollama:{DEFAULT_OLLAMA_MODEL}"
    return critic if critic in {m["id"] for m in available_models(env)} else None


def chat_provider(model_id: str, env: Mapping[str, str] = os.environ) -> ChatProvider:
    if model_id not in {m["id"] for m in available_models(env)}:
        raise ValueError(f"unknown model {model_id!r}")
    kind, model = model_id.split(":", 1)
    if kind == "scripted":
        return ScriptedChat()
    if kind == "anthropic":
        return AnthropicChat(model)
    return OllamaChat(model, env.get("JANETT_OLLAMA_HOST") or DEFAULT_OLLAMA_HOST)


def provider_from_env() -> Provider:
    kind = os.environ.get("JANETT_LLM", "ollama")
    model = os.environ.get("JANETT_LLM_MODEL")
    if kind == "ollama":
        model = model or DEFAULT_OLLAMA_MODEL
    if kind == "anthropic":
        return AnthropicProvider(model or DEFAULT_ANTHROPIC_MODEL)
    if kind in ("openai", "ollama"):
        if not model:
            raise RuntimeError(f"JANETT_LLM_MODEL is required when JANETT_LLM={kind}")
        if kind == "openai":
            return OpenAICompatProvider(model, base_url=None, api_key=os.environ.get("OPENAI_API_KEY"))
        url = os.environ.get("JANETT_OLLAMA_URL", DEFAULT_OLLAMA_URL)
        return OpenAICompatProvider(model, base_url=url, api_key="ollama", label="ollama")
    raise RuntimeError(f"JANETT_LLM must be anthropic, openai, or ollama (got {kind!r})")
