"""LLM provider adapters (Claude, OpenAI, Ollama). The only module that imports the vendor SDKs."""

import json
import os

import anthropic
import openai

from janett_ai.core.provider import Provider, ProviderError

DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5-5"
DEFAULT_OLLAMA_URL = "http://host.docker.internal:11434/v1"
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


def provider_from_env() -> Provider:
    kind = os.environ.get("JANETT_LLM", "anthropic")
    model = os.environ.get("JANETT_LLM_MODEL")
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
