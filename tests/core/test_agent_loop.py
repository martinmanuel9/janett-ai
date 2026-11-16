import json

from janett_ai.core.agent.loop import MAX_STEPS, TIME_LIMIT_S, AgentResult, run_agent, system_prompt
from janett_ai.core.provider import ChatTurn, FakeChatProvider, ProviderError, ToolCall
from janett_ai.core.records import FIELDS
from janett_ai.core.rules.model import load_seed_rules

SEED = next(r for r in load_seed_rules() if r.id == "SEED-LENGTH")
DRAFT = {
    "id": "uc14-len",
    "title": "Length matches",
    "cites": ["UC1.4"],
    "applies_to": SEED.applies_to,
    "kind": SEED.kind,
    "params": SEED.params.model_dump(),
}


def call(name, arguments, id="c1"):
    return ChatTurn(tool_calls=[ToolCall(id=id, name=name, arguments=arguments)])


def finish(findings=(), summary="done"):
    return call("finish", {"findings": list(findings), "summary": summary})


def run(ctx, turns, **kwargs):
    provider = FakeChatProvider(turns)
    steps = []
    result = run_agent(provider, ctx, lambda kind, content: steps.append((kind, content)), **kwargs)
    return provider, steps, result


def test_limits():
    assert (MAX_STEPS, TIME_LIMIT_S) == (15, 300)


def test_happy_path(ctx, planted):
    turns = [
        call("propose_rule", {"rule": DRAFT}),
        call("trial_run", {"rule_id": "AI-uc14-len"}),
        finish([{"rule_id": "AI-uc14-len", "explanation": "bad length"}]),
    ]
    _, steps, result = run(ctx, turns)
    assert isinstance(result, AgentResult)
    assert result.status == "done"
    assert result.error is None
    assert result.findings[0].packets == planted[0].packets
    assert [k for k, _ in steps] == ["model", "tool", "model", "tool", "model", "tool"]


def test_unknown_tool_goes_back_to_model(ctx):
    _, steps, result = run(ctx, [call("rm_rf", {}), finish()])
    assert result.status == "done"
    assert "error" in steps[1][1]["result"]


def test_string_arguments_parsed(ctx):
    _, steps, _ = run(ctx, [call("query_packets", '{"limit": 3}'), finish()])
    result = steps[1][1]["result"]
    assert "error" not in result
    assert len(result["rows"]) == 3


def test_bad_json_arguments_is_error_result(ctx):
    _, steps, result = run(ctx, [call("query_packets", "{nope"), finish()])
    assert steps[1][1]["result"] == {"error": "arguments must be a JSON object"}
    assert result.status == "done"


def test_non_object_arguments_is_error_result(ctx):
    _, steps, _ = run(ctx, [call("query_packets", "[1]"), finish()])
    assert steps[1][1]["result"] == {"error": "arguments must be a JSON object"}


def test_bad_json_arguments_stored_as_empty_dict_in_history(ctx):
    provider, _, _ = run(ctx, [call("query_packets", "{nope"), finish()])
    assistant = provider.calls[1][1][1]
    assert assistant["role"] == "assistant"
    assert assistant["tool_calls"][0]["arguments"] == {}


def test_string_arguments_stored_parsed_in_history(ctx):
    provider, _, _ = run(ctx, [call("query_packets", '{"limit": 3}'), finish()])
    assert provider.calls[1][1][1]["tool_calls"][0]["arguments"] == {"limit": 3}


def test_tool_message_is_json(ctx):
    provider, _, _ = run(ctx, [call("capture_summary", {}), finish()])
    tool_msg = provider.calls[1][1][2]
    assert tool_msg["role"] == "tool"
    assert json.loads(tool_msg["content"])["dis_packets"] == len(ctx.records)


def test_text_only_turn_gets_nudged(ctx):
    provider, _, result = run(ctx, [ChatTurn(text="thinking aloud"), finish()])
    last = provider.calls[1][1][-1]
    assert last == {"role": "user", "content": "Call a tool, or call finish to end the run."}
    assert result.status == "done"


def test_step_limit(ctx):
    provider, _, result = run(ctx, [call("capture_summary", {})] * 5, max_steps=3)
    assert result.status == "stopped"
    assert "step limit" in result.error
    assert len(provider.calls) == 3


def test_time_limit(ctx):
    times = iter([0, 0, 400, 400, 400])
    provider, _, result = run(ctx, [call("capture_summary", {}), finish()], clock=lambda: next(times))
    assert result.status == "stopped"
    assert result.error == "time limit reached"
    assert len(provider.calls) == 1


def test_stop_requested(ctx):
    provider, _, result = run(ctx, [finish()], stop_requested=lambda: True)
    assert result.status == "stopped"
    assert result.error == "stopped by the user"
    assert provider.calls == []


def test_provider_error_fails_run(ctx):
    _, steps, result = run(ctx, [ProviderError(message="connection refused")])
    assert result.status == "failed"
    assert "connection refused" in result.error
    assert steps == [("error", {"message": "connection refused"})]


def test_think_flag_is_passed(ctx):
    provider, _, _ = run(ctx, [finish()], think=True)
    assert provider.calls[0][3] is True


def test_system_prompt_contains_skill_and_requirement(ctx):
    prompt = system_prompt(ctx)
    assert "DIS conformance analyst" in prompt
    assert "finish" in prompt
    assert ctx.skill.body in prompt
    assert ctx.requirement.id in prompt and ctx.requirement.title in prompt and ctx.requirement.text in prompt
    assert all(name in prompt and info.description in prompt for name, info in FIELDS.items())
