import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from janett_ai import llm
from janett_ai.core.provider import ChatTurn, FakeProvider, Provider, ProviderError, ToolCall, ToolSpec
from janett_ai.llm import (
    AnthropicChat,
    AnthropicProvider,
    OllamaChat,
    OpenAICompatProvider,
    available_models,
    chat_provider,
    provider_from_env,
)
from janett_ai.testing import ScriptedChat

SCHEMA = {"type": "object", "properties": {"x": {"type": "integer"}}, "required": ["x"]}
STRICT_SCHEMA = {**SCHEMA, "additionalProperties": False}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in ("JANETT_LLM", "JANETT_LLM_MODEL", "JANETT_OLLAMA_URL", "JANETT_OLLAMA_HOST"):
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
    assert isinstance(p, OpenAICompatProvider)
    assert p.name == "ollama:ornith-1.5:35b-32k"


def test_provider_from_env_defaults_to_ornith():
    p = provider_from_env()
    assert p.name == "ollama:ornith-1.5:35b-32k"
    assert str(p.client.base_url).startswith("http://host.docker.internal:11434/v1")


def test_env_anthropic_explicit(monkeypatch):
    monkeypatch.setenv("JANETT_LLM", "anthropic")
    p = provider_from_env()
    assert isinstance(p, AnthropicProvider)
    assert p.name == "anthropic:claude-sonnet-5-5"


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


def _reply(*blocks, stop_reason="end_turn"):
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason)


def _text(text):
    return SimpleNamespace(type="text", text=text)


def test_anthropic_request_shape():
    client = MagicMock()
    client.messages.create.return_value = _reply(_text('{"x": 1}'))
    assert _anthropic(client).complete_json("sys", "usr", STRICT_SCHEMA) == {"x": 1}
    kw = client.messages.create.call_args.kwargs
    assert kw["model"] == "claude-sonnet-5-5"
    assert kw["max_tokens"] == 16000
    assert kw["system"] == "sys"
    assert kw["messages"] == [{"role": "user", "content": "usr"}]
    assert kw["output_config"] == {"format": {"type": "json_schema", "schema": STRICT_SCHEMA}}
    assert "tools" not in kw
    assert "tool_choice" not in kw


def test_anthropic_schema_adjusted_for_structured_outputs():
    client = MagicMock()
    client.messages.create.return_value = _reply(_text("{}"))
    schema = {
        "type": "object",
        "properties": {
            "n": {"type": "integer", "minimum": 0},
            "s": {"type": "string", "maxLength": 5},
            "items": {"type": "array", "items": {"type": "object", "properties": {}}},
        },
    }
    _anthropic(client).complete_json("s", "u", schema)
    sent = client.messages.create.call_args.kwargs["output_config"]["format"]["schema"]
    assert sent["additionalProperties"] is False
    assert sent["properties"]["items"]["items"]["additionalProperties"] is False
    assert "minimum" not in sent["properties"]["n"]
    assert "maxLength" not in sent["properties"]["s"]
    assert "additionalProperties" not in schema  # caller's schema is untouched


def test_anthropic_missing_text_block():
    client = MagicMock()
    client.messages.create.return_value = _reply()
    with pytest.raises(ProviderError):
        _anthropic(client).complete_json("s", "u", SCHEMA)


def test_anthropic_bad_json():
    client = MagicMock()
    client.messages.create.return_value = _reply(_text("nope"))
    with pytest.raises(ProviderError) as exc:
        _anthropic(client).complete_json("s", "u", SCHEMA)
    assert exc.value.raw == "nope"


@pytest.mark.parametrize("stop_reason", ["refusal", "max_tokens"])
def test_anthropic_abnormal_stop_reason(stop_reason):
    client = MagicMock()
    client.messages.create.return_value = _reply(_text('{"x": 1}'), stop_reason=stop_reason)
    with pytest.raises(ProviderError) as exc:
        _anthropic(client).complete_json("s", "u", SCHEMA)
    assert stop_reason in exc.value.raw


def test_anthropic_sdk_error():
    client = MagicMock()
    client.messages.create.side_effect = RuntimeError("boom")
    with pytest.raises(ProviderError) as exc:
        _anthropic(client).complete_json("s", "u", SCHEMA)
    assert exc.value.raw == "boom"
    assert str(exc.value) == "RuntimeError: boom"


def test_anthropic_missing_key_is_lazy(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("JANETT_LLM", "anthropic")
    p = provider_from_env()  # construction must not need a key
    with pytest.raises(ProviderError) as exc:
        p.complete_json("s", "u", SCHEMA)
    assert "ANTHROPIC_API_KEY" in exc.value.raw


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
    assert str(exc.value) == "RuntimeError: down"


# --- chat providers ---

TOOLS = [ToolSpec("capture_summary", "Summarize a capture.", {"type": "object", "properties": {}})]


def _ollama(handler, model="ornith-1.5:9b"):
    return OllamaChat(model, "http://ollama:11434", transport=httpx.MockTransport(handler))


def _ollama_reply(message, status=200):
    return lambda request: httpx.Response(status, json={"message": message})


def test_ollama_chat_parses_tool_calls():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"function": {"index": 0, "name": "capture_summary", "arguments": {}}}],
                }
            },
        )

    turn = _ollama(handler).chat("sys", [{"role": "user", "content": "go"}], TOOLS, think=False)
    assert turn == ChatTurn(text="", thinking="", tool_calls=[ToolCall("call_0", "capture_summary", {})])
    assert seen["url"] == "http://ollama:11434/api/chat"
    body = seen["body"]
    assert body["model"] == "ornith-1.5:9b"
    assert body["stream"] is False
    assert body["think"] is False
    assert body["messages"] == [{"role": "system", "content": "sys"}, {"role": "user", "content": "go"}]
    assert body["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "capture_summary",
                "description": "Summarize a capture.",
                "parameters": {"type": "object", "properties": {}},
            },
        }
    ]


def test_ollama_chat_keeps_ids_and_string_arguments():
    message = {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"id": "abc", "function": {"name": "t", "arguments": "raw"}}],
    }
    turn = _ollama(_ollama_reply(message)).chat("s", [], TOOLS, think=False)
    assert turn.tool_calls == [ToolCall("abc", "t", "raw")]


def test_ollama_chat_sends_tool_results():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "done"}})

    messages = [
        {"role": "user", "content": "go"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "call_0", "name": "capture_summary", "arguments": {"capture_id": 3}}],
        },
        {"role": "tool", "tool_call_id": "call_0", "name": "capture_summary", "content": "3 PDUs"},
    ]
    turn = _ollama(handler).chat("s", messages, TOOLS, think=False)
    assert turn.text == "done"
    sent = seen["body"]["messages"]
    assert sent[2] == {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": "capture_summary", "arguments": {"capture_id": 3}}}],
    }
    assert sent[3] == {"role": "tool", "content": "3 PDUs", "tool_name": "capture_summary"}


def test_ollama_thinking_returned():
    message = {"role": "assistant", "content": "answer", "thinking": "hmm"}
    turn = _ollama(_ollama_reply(message)).chat("s", [], [], think=True)
    assert (turn.text, turn.thinking, turn.tool_calls) == ("answer", "hmm", [])


def test_ollama_connection_error_is_provider_error():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(ProviderError, match="Can't reach Ollama at http://ollama:11434"):
        _ollama(handler).chat("s", [], [], think=False)


def test_ollama_timeout_is_provider_error():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(ProviderError, match="timed out"):
        _ollama(handler).chat("s", [], [], think=False)


def test_ollama_missing_model_message():
    def handler(request):
        return httpx.Response(404, json={"error": "model 'ornith-1.5:35b' not found"})

    with pytest.raises(ProviderError) as exc:
        _ollama(handler, model="ornith-1.5:35b").chat("s", [], [], think=False)
    assert str(exc.value) == "model ornith-1.5:35b isn't available in Ollama; run: ollama pull ornith-1.5:35b"


def test_ollama_missing_variant_says_how_to_create_it():
    def handler(request):
        return httpx.Response(404, json={"error": "model 'ornith-1.5:35b-32k' not found"})

    with pytest.raises(ProviderError) as exc:
        _ollama(handler, model="ornith-1.5:35b-32k").chat("s", [], [], think=False)
    assert str(exc.value) == (
        "model ornith-1.5:35b-32k isn't available in Ollama; run: ollama pull ornith-1.5:35b,"
        " then create ornith-1.5:35b-32k from it with PARAMETER num_ctx 32768 (see Models in the README)"
    )


def test_ollama_server_error_is_provider_error():
    def handler(request):
        return httpx.Response(500, text="kaput")

    with pytest.raises(ProviderError, match="500"):
        _ollama(handler).chat("s", [], [], think=False)


@pytest.mark.parametrize(
    "calls",
    [
        [{"id": "a"}],
        [{"function": {"arguments": {}}}],
        [{"function": "query_packets"}],
        ["query_packets"],
        {"function": {"name": "x"}},
    ],
)
def test_ollama_malformed_tool_call_is_provider_error(calls):
    handler = _ollama_reply({"role": "assistant", "content": "", "tool_calls": calls})
    with pytest.raises(ProviderError, match="Ollama returned a malformed tool call") as exc:
        _ollama(handler).chat("s", [], [], think=False)
    assert exc.value.raw


@pytest.mark.parametrize(
    "error",
    [
        "error parsing tool call: raw='{\"rule\": {' err=unexpected end",
        # Ollama 0.34 and later, with the llama-server runner.
        'llama-server returned invalid tool call arguments for "propose_rule": unexpected end of JSON input',
    ],
)
def test_ollama_tool_call_parse_error_asks_the_model_again(error):
    def handler(request):
        return httpx.Response(500, json={"error": error})

    turn = _ollama(handler).chat("s", [], [], think=False)
    assert turn == ChatTurn(text="(The tool call wasn't valid JSON.)", thinking="", tool_calls=[])


def _anthropic_chat(client):
    p = AnthropicChat("claude-sonnet-5-5")
    p.client = client
    return p


def test_anthropic_chat_reads_tool_use():
    client = MagicMock()
    client.messages.create.return_value = _reply(
        _text("looking"),
        SimpleNamespace(type="tool_use", id="tu_1", name="capture_summary", input={"capture_id": 3}),
        stop_reason="tool_use",
    )
    turn = _anthropic_chat(client).chat("sys", [{"role": "user", "content": "go"}], TOOLS, think=True)
    assert turn == ChatTurn(
        text="looking", thinking="", tool_calls=[ToolCall("tu_1", "capture_summary", {"capture_id": 3})]
    )
    kw = client.messages.create.call_args.kwargs
    assert kw["model"] == "claude-sonnet-5-5"
    assert kw["max_tokens"] == 16000
    assert kw["system"] == "sys"
    assert kw["tools"] == [
        {"name": "capture_summary", "description": "Summarize a capture.", "input_schema": TOOLS[0].parameters}
    ]
    assert "thinking" not in kw


def test_anthropic_chat_merges_tool_results():
    client = MagicMock()
    client.messages.create.return_value = _reply(_text("ok"))
    messages = [
        {"role": "user", "content": "go"},
        {
            "role": "assistant",
            "content": "calling",
            "tool_calls": [
                {"id": "a", "name": "t1", "arguments": {"x": 1}},
                {"id": "b", "name": "t2", "arguments": {}},
            ],
        },
        {"role": "tool", "tool_call_id": "a", "name": "t1", "content": "r1"},
        {"role": "tool", "tool_call_id": "b", "name": "t2", "content": "r2"},
    ]
    _anthropic_chat(client).chat("s", messages, TOOLS, think=False)
    sent = client.messages.create.call_args.kwargs["messages"]
    assert sent == [
        {"role": "user", "content": "go"},
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "calling"},
                {"type": "tool_use", "id": "a", "name": "t1", "input": {"x": 1}},
                {"type": "tool_use", "id": "b", "name": "t2", "input": {}},
            ],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "a", "content": "r1"},
                {"type": "tool_result", "tool_use_id": "b", "content": "r2"},
            ],
        },
    ]


def test_anthropic_chat_sdk_error():
    client = MagicMock()
    client.messages.create.side_effect = RuntimeError("boom")
    with pytest.raises(ProviderError, match="RuntimeError: boom"):
        _anthropic_chat(client).chat("s", [], [], think=False)


def test_anthropic_chat_missing_key_is_lazy(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    p = AnthropicChat("claude-sonnet-5-5")
    with pytest.raises(ProviderError, match="ANTHROPIC_API_KEY"):
        p.chat("s", [], [], think=False)


def test_available_models_hides_claude_without_key():
    models = available_models({})
    assert models == [
        {"id": "ollama:ornith-1.5:35b-32k", "label": "Ornith 1.5 35B, 32K context (local)", "default": True},
        {"id": "ollama:ornith-1.5:35b", "label": "Ornith 1.5 35B (local)", "default": False},
        {"id": "ollama:ornith-1.5:9b", "label": "Ornith 1.5 9B (local)", "default": False},
        {"id": "ollama:qwen3.6:latest", "label": "Qwen 3.6 36B (local)", "default": False},
    ]
    assert len(available_models({"ANTHROPIC_API_KEY": ""})) == 4


def test_available_models_shows_claude_with_key():
    models = available_models({"ANTHROPIC_API_KEY": "k"})
    assert models[-1] == {"id": "anthropic:claude-sonnet-5-5", "label": "Claude Sonnet 5.5 (cloud)", "default": False}


def test_chat_provider_builds_each_kind():
    env = {"ANTHROPIC_API_KEY": "k", "JANETT_OLLAMA_HOST": "http://box:11434"}
    ollama = chat_provider("ollama:ornith-1.5:9b", env)
    assert isinstance(ollama, OllamaChat)
    assert ollama.name == "ollama:ornith-1.5:9b"
    assert ollama.host == "http://box:11434"
    claude = chat_provider("anthropic:claude-sonnet-5-5", env)
    assert isinstance(claude, AnthropicChat)
    assert chat_provider("ollama:ornith-1.5:35b", {}).host == "http://host.docker.internal:11434"


def test_chat_provider_rejects_unknown_model():
    with pytest.raises(ValueError, match="bogus"):
        chat_provider("ollama:bogus", {})
    with pytest.raises(ValueError):
        chat_provider("anthropic:claude-sonnet-5-5", {})  # no key, so not offered


def test_available_models_offers_the_scripted_demo_only_when_enabled():
    assert all(m["id"] != "scripted:demo" for m in available_models({}))
    assert all(m["id"] != "scripted:demo" for m in available_models({"JANETT_SCRIPTED_MODEL": "0"}))
    models = available_models({"JANETT_SCRIPTED_MODEL": "1"})
    assert models[0] == {"id": "scripted:demo", "label": "Scripted demo (no model)", "default": True}
    assert [m["default"] for m in models[1:]] == [False, False, False, False]


def test_chat_provider_builds_the_scripted_demo():
    assert isinstance(chat_provider("scripted:demo", {"JANETT_SCRIPTED_MODEL": "1"}), ScriptedChat)
    with pytest.raises(ValueError):
        chat_provider("scripted:demo", {})


def test_keep_warm_loads_the_model_and_only_small_lane_models_stay_loaded():
    seen = []

    def handler(request):
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"done": True, "done_reason": "load"})

    chat = _ollama(handler, model="ornith-1.5:9b")
    chat.keep_warm()
    assert seen == [("/api/generate", {"model": "ornith-1.5:9b"})]
    assert chat.small_lane is True
    assert _ollama(handler, model="ornith-1.5:35b-32k").small_lane is False


def test_keep_warm_raises_a_refusal():
    chat = _ollama(lambda r: httpx.Response(503, json={"error": "GPU at 65C: too hot"}), model="ornith-1.5:9b")
    with pytest.raises(ProviderError, match="503"):
        chat.keep_warm()


def test_default_observer_is_the_small_ornith_for_ollama_runs():
    assert llm.default_observer("ollama:ornith-1.5:35b-32k") == "ollama:ornith-1.5:9b"
    assert llm.default_observer("ollama:qwen3.6:latest") == "ollama:ornith-1.5:9b"
    assert llm.default_observer("scripted:demo") == "scripted:demo"
    assert llm.default_observer("anthropic:claude") == "anthropic:claude"
