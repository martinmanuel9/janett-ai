import json

import httpx

from janett_ai.core.agent.loop import (
    BAD_JSON_MESSAGE,
    EMPTY_LIMIT,
    HISTORY_CHARS,
    MAX_STEPS,
    NO_TOOL_CALLS,
    RELATED_LIMIT,
    SEARCH_RESULT_CHARS,
    START_MESSAGE,
    STOPPED_SUMMARY,
    TEXT_CHARS,
    TIME_LIMIT_S,
    TOOL_RESULT_CHARS,
    AgentResult,
    first_message,
    fit_history,
    history_budget,
    run_agent,
    system_prompt,
    tool_content,
)
from janett_ai.core.embeddings import HashEmbedder, embed_pending
from janett_ai.core.provider import BAD_TOOL_CALL_TEXT, ChatTurn, FakeChatProvider, ProviderError
from janett_ai.core.records import FIELDS
from janett_ai.core.standard import StandardRequirement
from janett_ai.llm import OllamaChat
from tests.agent_turns import DRAFT, call, finish, happy_turns


def run(ctx, turns, **kwargs):
    provider = FakeChatProvider(turns)
    steps = []
    result = run_agent(provider, ctx, lambda kind, content: steps.append((kind, content)), **kwargs)
    return provider, steps, result


def test_limits():
    assert (MAX_STEPS, TIME_LIMIT_S) == (25, 300)


def test_happy_path(ctx, planted):
    _, steps, result = run(ctx, happy_turns())
    assert isinstance(result, AgentResult)
    assert result.status == "done"
    assert result.error is None
    assert result.findings[0].packets == planted[0].packets
    assert [k for k, _ in steps] == [
        "model",
        "tool",
        "policy_check",
        "model",
        "component_start",
        "tool",
        "component_end",
        "model",
        "tool",
    ]
    assert steps[4][1] == steps[6][1] == {"component": "execution"}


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


def test_off_target_rule_goes_back_to_model(ctx):
    exercise = {
        "id": "uc12-exercise",
        "title": "Exercise ID is not 0",
        "cites": ["UC1.2"],
        "applies_to": None,
        "kind": "field",
        "params": {"field": "exercise_id", "op": "ne", "value": 0},
    }
    _, steps, result = run(ctx, [call("propose_rule", {"rule": exercise}), *happy_turns()])
    assert 'set cites to ["UC1.4"]' in steps[1][1]["result"]["error"]
    assert result.status == "done"
    assert [f.rule_id for f in result.findings] == ["AI-uc14-len"]
    assert [r.id for r in ctx.store.rules("draft")] == ["AI-uc14-len"]


def test_unparsable_ollama_tool_call_is_retried(ctx):
    replies = iter(
        [
            httpx.Response(500, json={"error": "error parsing tool call: raw='{' err=unexpected end of JSON input"}),
            httpx.Response(200, json={"message": {"content": "", "tool_calls": [_ollama_finish()]}}),
        ]
    )
    provider = OllamaChat("m", "http://ollama", transport=httpx.MockTransport(lambda request: next(replies)))
    steps = []
    result = run_agent(provider, ctx, lambda kind, content: steps.append((kind, content)))
    assert result.status == "done"
    assert steps[0][1]["text"] == "(The tool call wasn't valid JSON.)"


def _ollama_finish():
    return {"function": {"name": "finish", "arguments": {"findings": [], "summary": "clean"}}}


def test_brief_without_vectors_is_the_plain_start_message(ctx):
    assert first_message(ctx) == START_MESSAGE


def test_brief_lists_related_capped(ctx):
    ctx.embedder = HashEmbedder()
    filler = " ".join(["invented length header words"] * 30)
    ctx.store.upsert_standard_requirements(
        [
            StandardRequirement(
                requirement_id=f"S-{i}", revision=1, text=f"{filler} sentence {i}.", level="shall", status="approved"
            )
            for i in range(8)
        ]
    )
    embed_pending(ctx.store, ctx.embedder, "standard")
    message = first_message(ctx)
    head, section = message.split("\n\n", 1)
    assert head == START_MESSAGE
    assert section.startswith("Related standard requirements")
    assert len(section) <= RELATED_LIMIT
    assert section.count("(revision 1), shall:") <= 5
    assert "S-" in section


def test_brief_lists_five_related_when_short(ctx):
    ctx.embedder = HashEmbedder()
    ctx.store.upsert_standard_requirements(
        [
            StandardRequirement(requirement_id=f"S-{i}", revision=1, text=f"Short {i}.", level="may", status="approved")
            for i in range(8)
        ]
    )
    embed_pending(ctx.store, ctx.embedder, "standard")
    section = first_message(ctx).split("\n\n", 1)[1]
    assert section.count("(revision 1), may:") == 5


def test_brief_of_an_ipv6_run_has_no_related_section(ctx6):
    ctx6.embedder = HashEmbedder()
    ctx6.store.upsert_standard_requirements(
        [StandardRequirement(requirement_id="S-1", revision=1, text="Short.", level="may", status="approved")]
    )
    embed_pending(ctx6.store, ctx6.embedder, "standard")
    assert first_message(ctx6) == START_MESSAGE


def test_policy_check_recorded_after_propose_rule(ctx):
    bad = {**DRAFT, "cites": ["UC1.2"]}
    _, steps, _ = run(ctx, [call("propose_rule", {"rule": bad}), *happy_turns()])
    checks = [c for k, c in steps if k == "policy_check"]
    assert [c["passed"] for c in checks] == [False, True]
    assert checks[0]["rule_id"] is None and 'set cites to ["UC1.4"]' in checks[0]["problems"][0]
    assert checks[1] == {"rule_id": "AI-uc14-len", "passed": True, "problems": []}
    kinds = [k for k, _ in steps]
    assert kinds[kinds.index("tool") + 1] == "policy_check"


def _tool(name, size, id="t"):
    return {"role": "tool", "tool_call_id": id, "name": name, "content": "r" * size}


def _said(text):
    return {"role": "assistant", "content": text, "tool_calls": []}


def test_tool_content_cuts_long_results_with_a_note():
    assert tool_content({"a": 1}) == '{"a": 1}'
    cut = json.loads(tool_content({"matched": 90, "rows": [{"index": i, "text": "x" * 900} for i in range(50)]}))
    assert len(json.dumps(cut)) <= TOOL_RESULT_CHARS
    assert cut["matched"] == 90 and cut["rows"][0]["index"] == 0 and "cut" in cut


def test_search_results_lose_whole_passages_not_text():
    passages = [{"chunk_id": f"p{i}#1", "text": "word " * 150} for i in range(5)]
    cut = json.loads(tool_content({"passages": passages}, "search_spec"))
    assert len(json.dumps(cut)) <= SEARCH_RESULT_CHARS == 3000
    assert 1 <= len(cut["passages"]) < 5
    assert all(p["text"] == "word " * 150 for p in cut["passages"])


def test_fit_history_under_budget_changes_nothing():
    messages = [{"role": "user", "content": "start"}, _said("hi"), _tool("search_spec", 100)]
    assert fit_history(messages) == (messages, 0)


def test_fit_history_stubs_the_oldest_large_results_and_keeps_the_start():
    start = {"role": "user", "content": "s" * 20000}
    messages = [start] + [m for i in range(6) for m in (_said("x"), _tool("search_spec", 1500))]
    messages.append(_tool("trial_run", 120))
    sent, trimmed = fit_history(messages)
    assert sent[0] is start and trimmed >= 1
    assert sum(len(m["content"] or "") for m in sent[1:]) <= HISTORY_CHARS
    assert '"trimmed": "This search_spec result was removed' in sent[2]["content"]
    assert sent[-1]["content"] == "r" * 120 and sent[-2]["content"] == "r" * 1500
    assert messages[2]["content"] == "r" * 1500  # the run's own history is untouched


def test_fit_history_keeps_small_state_results():
    messages = [{"role": "user", "content": "s"}, _tool("propose_rule", 60)] + [_said("y" * 3000) for _ in range(4)]
    sent, _ = fit_history(messages)
    assert sent[1]["content"] == "r" * 60
    assert len(sent[2]["content"]) == TEXT_CHARS


def test_long_runs_send_the_model_a_bounded_history(ctx):
    turns = [call("query_packets", {"limit": 50}, id=f"q{i}") for i in range(10)] + [finish()]
    provider = FakeChatProvider(turns)
    steps = []
    run_agent(provider, ctx, record=lambda k, c: steps.append((k, c)))
    for _, messages, _, _ in provider.calls:
        assert sum(len(m.get("content") or "") for m in messages[1:]) <= HISTORY_CHARS + 2 * TOOL_RESULT_CHARS
    assert any(c.get("trimmed") for k, c in steps if k == "model")


def test_a_bad_tool_call_gets_a_specific_nudge(ctx):
    provider = FakeChatProvider([ChatTurn(text=BAD_TOOL_CALL_TEXT), finish()])
    run_agent(provider, ctx, record=lambda k, c: None)
    assert provider.calls[1][1][-1] == {"role": "user", "content": BAD_JSON_MESSAGE}


def test_a_checklist_round_that_stops_keeps_its_failing_rules(ctx, planted):
    ctx.clauses = ["The length counts every octet."]
    turns = [call("propose_rule", {"rule": DRAFT}), call("trial_run", {"rule_id": "AI-uc14-len"})]
    result = run_agent(FakeChatProvider(turns), ctx, record=lambda k, c: None, max_steps=2)
    assert result.status == "stopped" and result.error == "step limit reached (2 steps)"
    (finding,) = result.findings
    assert (finding.rule_id, finding.status) == ("AI-uc14-len", "inconclusive")
    assert finding.packets == planted[0].packets and result.summary == STOPPED_SUMMARY


def test_a_stop_without_a_checklist_keeps_no_findings(ctx):
    turns = [call("propose_rule", {"rule": DRAFT}), call("trial_run", {"rule_id": "AI-uc14-len"})]
    result = run_agent(FakeChatProvider(turns), ctx, record=lambda k, c: None, max_steps=2)
    assert result.status == "stopped" and result.findings == []


def test_history_budget_follows_the_context_window():
    class Window:
        def __init__(self, tokens):
            self.context_tokens = tokens

    assert history_budget(FakeChatProvider([])) == HISTORY_CHARS == 8000
    assert history_budget(Window(8192)) == HISTORY_CHARS
    assert history_budget(Window(16384)) == 16384 * 4 - 24000
    assert history_budget(Window(32768)) == 60000
    assert OllamaChat("ornith-1.5:35b-32k", "http://x").context_tokens == 32768
    assert OllamaChat("ornith-1.5:35b", "http://x").context_tokens == 8192


def test_two_empty_turns_in_a_row_stop_the_run(ctx):
    empty = ChatTurn(thinking="Long thoughts and no call.")
    provider, _, result = run(ctx, [empty, empty, finish()])
    assert result.status == "stopped"
    assert result.error == NO_TOOL_CALLS == "The model stopped calling tools."
    assert len(provider.calls) == EMPTY_LIMIT == 2
    assert provider.calls[1][1][-1] == {"role": "user", "content": "Call a tool, or call finish to end the run."}


def test_one_empty_turn_gets_a_reminder_and_the_run_goes_on(ctx):
    empty = ChatTurn(thinking="Long thoughts and no call.")
    _, _, result = run(ctx, [empty, call("capture_summary", {}), empty, finish()])
    assert result.status == "done"


def test_system_prompt_ends_with_the_style_skill(ctx):
    assert not system_prompt(ctx).endswith("Write short sentences.")
    ctx.style = "Write short sentences."
    assert system_prompt(ctx).endswith("\n\nWrite short sentences.")
