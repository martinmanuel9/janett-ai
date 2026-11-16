from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from janett_ai.core.provider import FakeProvider, Provider, ProviderError
from janett_ai.llm import AnthropicProvider, OpenAICompatProvider, provider_from_env

SCHEMA = {"type": "object", "properties": {"x": {"type": "integer"}}, "required": ["x"]}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in ("JANETT_LLM", "JANETT_LLM_MODEL", "JANETT_OLLAMA_URL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")


def test_fake_provider_order():
    fake = FakeProvider([{"a": 1}, {"b": 2}])
    assert fake.complete_json("s1", "u1", {}) == {"a": 1}
    assert fake.complete_json("s2", "u2", {}) == {"b": 2}
    assert fake.calls == [("s1", "u1"), ("s2", "u2")]
    assert fake.name == "fake:fake"
    assert isinstance(fake, Provider)


def test_fake_provider_string_raises():
    fake = FakeProvider(["not json"])
    with pytest.raises(ProviderError) as exc:
        fake.complete_json("s", "u", {})
    assert exc.value.raw == "not json"
    assert str(exc.value) == "model returned unusable output"


def test_env_default():
    p = provider_from_env()
    assert isinstance(p, AnthropicProvider)
    assert p.model == "claude-sonnet-5-5"
    assert p.name == "anthropic:claude-sonnet-5-5"


def test_env_ollama_needs_model(monkeypatch):
    monkeypatch.setenv("JANETT_LLM", "ollama")
    with pytest.raises(RuntimeError, match="JANETT_LLM_MODEL"):
        provider_from_env()


def test_env_openai_needs_model(monkeypatch):
    monkeypatch.setenv("JANETT_LLM", "openai")
    with pytest.raises(RuntimeError, match="JANETT_LLM_MODEL"):
        provider_from_env()


def test_env_ollama_defaults(monkeypatch):
    monkeypatch.setenv("JANETT_LLM", "ollama")
    monkeypatch.setenv("JANETT_LLM_MODEL", "llama3")
    p = provider_from_env()
    assert isinstance(p, OpenAICompatProvider)
    assert p.name == "ollama:llama3"
    assert str(p.client.base_url).startswith("http://host.docker.internal:11434/v1")


def test_env_unknown_provider(monkeypatch):
    monkeypatch.setenv("JANETT_LLM", "bogus")
    with pytest.raises(RuntimeError, match="JANETT_LLM"):
        provider_from_env()


def _anthropic(client):
    p = AnthropicProvider("claude-sonnet-5-5")
    p.client = client
    return p


def test_anthropic_request_shape():
    client = MagicMock()
    block = SimpleNamespace(type="tool_use", input={"x": 1})
    client.messages.create.return_value = SimpleNamespace(content=[block])
    assert _anthropic(client).complete_json("sys", "usr", SCHEMA) == {"x": 1}
    kw = client.messages.create.call_args.kwargs
    assert kw["model"] == "claude-sonnet-5-5"
    assert kw["max_tokens"] == 4096
    assert kw["system"] == "sys"
    assert kw["messages"] == [{"role": "user", "content": "usr"}]
    (tool,) = kw["tools"]
    assert tool["input_schema"] == SCHEMA
    assert kw["tool_choice"] == {"type": "tool", "name": tool["name"]}


def test_anthropic_missing_tool_block():
    client = MagicMock()
    client.messages.create.return_value = SimpleNamespace(content=[SimpleNamespace(type="text", text="hi")])
    with pytest.raises(ProviderError) as exc:
        _anthropic(client).complete_json("s", "u", SCHEMA)
    assert exc.value.raw == "hi"


def test_anthropic_sdk_error():
    client = MagicMock()
    client.messages.create.side_effect = RuntimeError("boom")
    with pytest.raises(ProviderError) as exc:
        _anthropic(client).complete_json("s", "u", SCHEMA)
    assert exc.value.raw == "boom"


def _openai(content):
    p = OpenAICompatProvider("gpt-x", base_url=None, api_key="k")
    client = MagicMock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
    )
    p.client = client
    return p, client


def test_openai_request_shape():
    p, client = _openai('{"x": 2}')
    assert p.complete_json("sys", "usr", SCHEMA) == {"x": 2}
    kw = client.chat.completions.create.call_args.kwargs
    assert kw["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "response", "schema": SCHEMA, "strict": False},
    }
    assert kw["messages"] == [{"role": "system", "content": "sys"}, {"role": "user", "content": "usr"}]


def test_openai_bad_json():
    p, _ = _openai("nope")
    with pytest.raises(ProviderError) as exc:
        p.complete_json("s", "u", SCHEMA)
    assert exc.value.raw == "nope"


def test_openai_non_object_json():
    p, _ = _openai("[1]")
    with pytest.raises(ProviderError):
        p.complete_json("s", "u", SCHEMA)


def test_openai_sdk_error():
    p, client = _openai("{}")
    client.chat.completions.create.side_effect = RuntimeError("down")
    with pytest.raises(ProviderError) as exc:
        p.complete_json("s", "u", SCHEMA)
    assert exc.value.raw == "down"
