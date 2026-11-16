"""LLM provider adapters (Claude, OpenAI, Ollama). The only module that imports the vendor SDKs."""

import json
import os

import anthropic
import openai

from janett_ai.core.provider import Provider, ProviderError

DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5-5"
DEFAULT_OLLAMA_URL = "http://host.docker.internal:11434/v1"
TOOL_NAME = "respond"


class AnthropicProvider:
    def __init__(self, model: str):
        self.model = model
        self.name = f"anthropic:{model}"
        self.client = anthropic.Anthropic()

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=4096,
                system=system,
                messages=[{"role": "user", "content": user}],
                tools=[{"name": TOOL_NAME, "description": "Return the structured response.", "input_schema": schema}],
                tool_choice={"type": "tool", "name": TOOL_NAME},
            )
        except Exception as exc:
            raise ProviderError(raw=str(exc)) from exc
        for block in response.content:
            if block.type == "tool_use":
                if not isinstance(block.input, dict):
                    raise ProviderError(raw=str(block.input))
                return block.input
        text = "".join(getattr(b, "text", "") for b in response.content)
        raise ProviderError(raw=text)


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
            raise ProviderError(raw=str(exc)) from exc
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
