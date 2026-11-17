from janett_ai.core.agent.loop import START_MESSAGE
from janett_ai.core.agent.roles import (
    NO_DECISION,
    NO_TRIAL,
    Decision,
    Observation,
    RunSettings,
    pick_packets,
    run_roles,
)
from janett_ai.core.provider import ChatTurn, FakeChatProvider
from tests.agent_turns import CITATIONS, call, finish, happy_turns, index_invented_spec


def observe(assessment="agree", citations=CITATIONS, fields=("length",), explanation="The length is wrong."):
    return call(
        "observe",
        {"assessment": assessment, "explanation": explanation, "citations": list(citations), "fields": list(fields)},
    )


def decide(action="accept", reason="The rule holds."):
    return call("decide", {"action": action, "reason": reason})


def run(ctx, turns, critic=None, stop_requested=lambda: False, **settings):
    """Runs the roles with a scripted controller. Returns the controller, the steps, and the result."""
    controller = FakeChatProvider(turns)
    steps = []
    result = run_roles(
        controller,
        critic,
        ctx,
        RunSettings(**settings),
        record=lambda kind, content, role, round: steps.append((kind, content, role, round)),
        stop_requested=stop_requested,
        think=False,
    )
    return controller, steps, result


def observations(steps):
    return [Observation.model_validate(c) for k, c, _, _ in steps if k == "observation"]


def decisions(steps):
    return [Decision.model_validate(c) for k, c, _, _ in steps if k == "decision"]


def observer_calls(provider):
    return [c for c in provider.calls if c[2] == ["observe"]]


def test_settings_defaults():
    assert RunSettings().model_dump() == {"observer_budget": 8, "rounds": 1, "time_limit_s": 900}


def test_pick_packets_flagged_first_then_evenly_spaced():
    records = [{"index": i} for i in range(1, 101)]
    assert pick_packets(records, flagged=[5, 7], budget=5) == [5, 7, 1, 35, 68]


def test_pick_packets_caps_flagged_and_handles_small_captures():
    records = [{"index": i} for i in range(1, 4)]
    assert pick_packets(records, flagged=[3, 1], budget=1) == [1]
    assert pick_packets(records, flagged=[2], budget=10) == [2, 1, 3]
    assert pick_packets(records, flagged=[2], budget=0) == []


def test_observer_dispute_with_verified_citation_keeps_findings(ctx, planted):
    index_invented_spec(ctx.store)
    _, steps, result = run(ctx, [*happy_turns(), observe("dispute"), decide()], observer_budget=1)
    assert result.status == "done"
    (finding,) = result.findings
    assert (finding.packets, finding.status) == (planted[0].packets, "confirmed")
    (obs,) = observations(steps)
    assert (obs.assessment, obs.outcome, obs.packet, obs.round) == ("dispute", "fail", planted[0].packets[0], 1)
    assert (obs.rule_id, obs.rule_version) == ("AI-uc14-len", 1)
    assert [c.status for c in obs.citations] == ["verified"]
    assert obs.fields == ["length"]
    assert [(k, role) for k, _, role, _ in steps if k in ("observation", "decision")] == [
        ("observation", "observer"),
        ("decision", "controller"),
    ]
    assert {role for k, _, role, _ in steps if k in ("model", "tool")} == {"controller"}


def test_observer_prompt_lists_passages_and_fields(ctx):
    index_invented_spec(ctx.store)
    controller, _, _ = run(ctx, [*happy_turns(), observe(), decide()], observer_budget=1)
    (call_,) = observer_calls(controller)
    prompt = call_[1][0]["content"]
    assert "[p1#1] Invented spec text for tests:" in prompt
    assert "- length: " in prompt


def test_observer_prompt_gives_only_this_packets_verdict(ctx):
    # The trial's detail describes the failing packets, so it would mislead the observer on a passing one.
    index_invented_spec(ctx.store)
    controller, _, _ = run(ctx, [*happy_turns(), observe(), decide()], observer_budget=1)
    (call_,) = observer_calls(controller)
    prompt = call_[1][0]["content"]
    assert "Trial result" not in prompt
    assert "The rule's verdict on this packet: " in prompt


def test_unflagged_packet_outcome_is_pass(ctx, planted):
    index_invented_spec(ctx.store)
    _, steps, _ = run(ctx, [*happy_turns(), observe(), observe(), decide()], observer_budget=2)
    first, second = observations(steps)
    assert (first.packet, first.outcome) == (planted[0].packets[0], "fail")
    assert second.outcome == "pass"


def test_observation_with_invalid_quote_is_unsupported(ctx):
    index_invented_spec(ctx.store)
    bad = [{"chunk_id": "p1#1", "quote": "words that the passage never says"}]
    _, steps, result = run(ctx, [*happy_turns(), observe("dispute", citations=bad), decide()], observer_budget=1)
    (obs,) = observations(steps)
    assert obs.assessment == "unsupported"
    assert "Quote not found in DIS p. 1" in obs.explanation
    assert [c.status for c in obs.citations] == ["invalid"]
    assert result.findings[0].status == "confirmed"


def test_observation_citing_an_unretrieved_passage_is_unsupported(ctx):
    index_invented_spec(ctx.store)
    other = [{"chunk_id": "p9#1", "quote": "anything"}]
    _, steps, _ = run(ctx, [*happy_turns(), observe(citations=other), decide()], observer_budget=1)
    (obs,) = observations(steps)
    assert obs.assessment == "unsupported"
    assert "p9#1" in obs.explanation


def test_observation_naming_missing_field_is_unsupported(ctx):
    index_invented_spec(ctx.store)
    _, steps, _ = run(ctx, [*happy_turns(), observe(fields=["no_such_field"]), decide()], observer_budget=1)
    (obs,) = observations(steps)
    assert obs.assessment == "unsupported"
    assert "no_such_field" in obs.explanation


def test_critic_challenge_triggers_one_revision(ctx):
    index_invented_spec(ctx.store)
    critic = FakeChatProvider([call("critique", {"stance": "challenge", "reason": "Look again.", "citations": []})])
    turns = [*happy_turns(), observe("agree"), observe("dispute"), decide()]
    controller, steps, _ = run(ctx, turns, critic=critic, observer_budget=1)
    (obs,) = observations(steps)
    assert obs.assessment == "dispute"
    assert obs.initial["assessment"] == "agree"
    assert (obs.critique.stance, obs.critique.reason) == ("challenge", "Look again.")
    assert len(observer_calls(controller)) == 2
    assert "Look again." in observer_calls(controller)[1][1][0]["content"]
    assert [c[2] for c in critic.calls] == [["critique"]]


def test_critic_uphold_keeps_the_observation(ctx):
    index_invented_spec(ctx.store)
    critic = FakeChatProvider([call("critique", {"stance": "uphold", "reason": "Fine.", "citations": CITATIONS})])
    controller, steps, _ = run(ctx, [*happy_turns(), observe(), decide()], critic=critic, observer_budget=1)
    (obs,) = observations(steps)
    assert (obs.assessment, obs.initial, obs.critique.stance) == ("agree", None, "uphold")
    assert [c.status for c in obs.critique.citations] == ["verified"]
    assert len(observer_calls(controller)) == 1


def test_critic_skips_agreement_on_unflagged_packet(ctx):
    index_invented_spec(ctx.store)
    critic = FakeChatProvider([call("critique", {"stance": "uphold", "reason": "Fine.", "citations": []})])
    _, steps, _ = run(ctx, [*happy_turns(), observe(), observe(), decide()], critic=critic, observer_budget=2)
    first, second = observations(steps)
    assert first.critique is not None and second.critique is None
    assert len(critic.calls) == 1


def test_no_critic_means_no_critique(ctx):
    index_invented_spec(ctx.store)
    _, steps, _ = run(ctx, [*happy_turns(), observe("dispute"), decide()], observer_budget=1)
    (obs,) = observations(steps)
    assert obs.critique is None


def test_revise_rule_runs_a_second_round_then_stops_at_limit(ctx):
    index_invented_spec(ctx.store)
    second_round = [
        call("trial_run", {"rule_id": "AI-uc14-len"}),
        finish([{"rule_id": "AI-uc14-len", "explanation": "still bad"}], summary="round two"),
    ]
    turns = [
        *happy_turns(),
        observe("dispute"),
        decide("revise_rule", "The observer disputes packet 1."),
        *second_round,
        observe(),
        decide("revise_rule", "Try again."),
    ]
    controller, steps, result = run(ctx, turns, observer_budget=1, rounds=2)
    assert result.status == "done"
    assert [(d.round, d.action, d.final) for d in decisions(steps)] == [
        (1, "revise_rule", False),
        (2, "revise_rule", True),
    ]
    starts = [c[1][0]["content"] for c in controller.calls if len(c[1]) == 1 and "finish" in c[2]]
    assert starts[0] == START_MESSAGE
    assert len(starts) == 2
    assert "The observer disputes packet 1." in starts[1] and "dispute" in starts[1]
    assert (result.findings[0].note, result.summary) == ("still bad", "round two")
    assert {r for k, _, _, r in steps if k == "observation"} == {1, 2}


def test_rerun_observer_reviews_only_disputed_packets(ctx, planted):
    index_invented_spec(ctx.store)
    turns = [
        *happy_turns(),
        observe("dispute"),
        observe("agree"),
        decide("rerun_observer", "Check the dispute again."),
        observe("agree"),
        decide("accept"),
    ]
    controller, steps, _ = run(ctx, turns, observer_budget=2, rounds=2)
    round_two = [o for o in observations(steps) if o.round == 2]
    assert [o.packet for o in round_two] == [planted[0].packets[0]]
    assert sum(1 for c in controller.calls if "finish" in c[2]) == 3
    assert [(d.action, d.final) for d in decisions(steps)] == [("rerun_observer", False), ("accept", True)]


def test_junk_tool_calls_degrade_without_failing(ctx):
    index_invented_spec(ctx.store)
    junk = call("decide", {"action": "explode", "reason": "x"})
    turns = [*happy_turns(), ChatTurn(text="hmm"), ChatTurn(text="still hmm"), junk, junk]
    _, steps, result = run(ctx, turns, observer_budget=1)
    assert result.status == "done"
    (obs,) = observations(steps)
    assert obs.assessment == "error"
    (decision,) = decisions(steps)
    assert (decision.action, decision.reason, decision.final) == ("stop", NO_DECISION, True)
    assert NO_DECISION == "The controller gave no valid decision."


def test_observer_provider_error_is_an_error_observation(ctx):
    from janett_ai.core.provider import ProviderError

    index_invented_spec(ctx.store)
    turns = [*happy_turns(), ProviderError(message="connection refused"), decide()]
    _, steps, result = run(ctx, turns, observer_budget=1)
    (obs,) = observations(steps)
    assert obs.assessment == "error" and "connection refused" in obs.explanation
    assert result.status == "done"


def test_budget_zero_skips_observer(ctx):
    index_invented_spec(ctx.store)
    controller, steps, result = run(ctx, [*happy_turns(), decide()], observer_budget=0)
    assert observations(steps) == []
    assert observer_calls(controller) == []
    assert [d.action for d in decisions(steps)] == ["accept"]
    assert result.status == "done"


def test_no_trial_run_skips_observer_and_stops(ctx):
    controller, steps, result = run(ctx, [finish()])
    assert result.status == "done"
    assert observations(steps) == []
    (decision,) = decisions(steps)
    assert (decision.action, decision.reason, decision.final) == ("stop", NO_TRIAL, True)
    assert NO_TRIAL == "No rule was trial-run, so there was nothing to observe."
    assert len(controller.calls) == 1


def test_stop_during_observer_keeps_finished_observations(ctx):
    index_invented_spec(ctx.store)
    controller = FakeChatProvider([*happy_turns(), observe(), observe(), decide()])
    steps = []

    def record(kind, content, role, round):
        steps.append((kind, content, role, round))

    result = run_roles(
        controller,
        None,
        ctx,
        RunSettings(observer_budget=2),
        record=record,
        stop_requested=lambda: any(k == "observation" for k, *_ in steps),
        think=False,
    )
    assert (result.status, result.error) == ("stopped", "stopped by the user")
    assert len(observations(steps)) == 1
    assert decisions(steps) == []
    assert result.findings[0].rule_id == "AI-uc14-len"


def test_run_time_limit_stops_the_run(ctx):
    index_invented_spec(ctx.store)
    ticks = iter(range(0, 10_000, 100))
    controller = FakeChatProvider([*happy_turns(), observe(), decide()])
    result = run_roles(
        controller,
        None,
        ctx,
        RunSettings(observer_budget=1, time_limit_s=250),
        record=lambda *_: None,
        stop_requested=lambda: False,
        think=False,
        clock=lambda: next(ticks),
    )
    assert (result.status, result.error) == ("stopped", "time limit reached")


def test_unicode_digit_chunk_id_from_observer_keeps_findings(ctx, planted):
    index_invented_spec(ctx.store)
    odd = [{"chunk_id": "p1#²", "quote": "anything"}]
    _, steps, result = run(ctx, [*happy_turns(), observe("dispute", citations=odd), decide()], observer_budget=1)
    assert result.status == "done"
    assert result.findings[0].packets == planted[0].packets
    (obs,) = observations(steps)
    assert obs.assessment == "unsupported"
    assert [c.status for c in obs.citations] == ["invalid"]


def test_observer_crash_is_an_error_observation(ctx, monkeypatch):
    from janett_ai.core.agent import roles

    index_invented_spec(ctx.store)

    def boom(*_):
        raise ValueError("bad chunk")

    monkeypatch.setattr(roles, "cite_chunk", boom)
    _, steps, result = run(ctx, [*happy_turns(), observe("dispute"), decide()], observer_budget=1)
    assert result.status == "done"
    assert result.findings[0].rule_id == "AI-uc14-len"
    (obs,) = observations(steps)
    assert obs.assessment == "error"
    assert "ValueError: bad chunk" in obs.explanation
    assert [d.action for d in decisions(steps)] == ["accept"]


def test_critic_crash_leaves_the_observation_without_critique(ctx, monkeypatch):
    from janett_ai.core.agent import roles

    index_invented_spec(ctx.store)
    critic = FakeChatProvider(
        [call("critique", {"stance": "uphold", "reason": "Fine.", "citations": [{"chunk_id": "x", "quote": "y"}]})]
    )
    real = roles.cite_chunk
    seen = []

    def flaky(*args):
        seen.append(args)
        if len(seen) > 1:  # the observer's citation checks; the critic's crashes
            raise ValueError("bad chunk")
        return real(*args)

    monkeypatch.setattr(roles, "cite_chunk", flaky)
    _, steps, result = run(ctx, [*happy_turns(), observe(), decide()], critic=critic, observer_budget=1)
    assert result.status == "done"
    assert result.findings
    (obs,) = observations(steps)
    assert (obs.assessment, obs.critique) == ("agree", None)


def test_decision_crash_stops_with_the_error(ctx, monkeypatch):
    from janett_ai.core.agent import roles

    index_invented_spec(ctx.store)

    def boom(*_):
        raise RuntimeError("prompt broke")

    monkeypatch.setattr(roles, "_decision_prompt", boom)
    _, steps, result = run(ctx, [*happy_turns(), observe()], observer_budget=1)
    assert result.status == "done"
    assert result.findings[0].rule_id == "AI-uc14-len"
    (decision,) = decisions(steps)
    assert (decision.action, decision.final) == ("stop", True)
    assert "RuntimeError: prompt broke" in decision.reason


def test_observer_setup_crash_stops_with_the_error(ctx, monkeypatch):
    from janett_ai.core.agent import roles

    index_invented_spec(ctx.store)

    def boom(*_):
        raise RuntimeError("search broke")

    monkeypatch.setattr(roles, "search_passages", boom)
    _, steps, result = run(ctx, [*happy_turns()], observer_budget=1)
    assert result.status == "done"
    assert result.findings[0].rule_id == "AI-uc14-len"
    assert observations(steps) == []
    (decision,) = decisions(steps)
    assert (decision.action, decision.final) == ("stop", True)
    assert "RuntimeError: search broke" in decision.reason


def test_time_limit_during_observer_stops_before_the_next_packet(ctx):
    index_invented_spec(ctx.store)
    controller = FakeChatProvider([*happy_turns(), observe(), observe(), decide()])
    steps = []
    result = run_roles(
        controller,
        None,
        ctx,
        RunSettings(observer_budget=2, time_limit_s=250),
        record=lambda kind, content, role, round: steps.append((kind, content, role, round)),
        stop_requested=lambda: False,
        think=False,
        clock=lambda: 1000 if any(k == "observation" for k, *_ in steps) else 0,
    )
    assert (result.status, result.error) == ("stopped", "time limit reached")
    assert len(observations(steps)) == 1
    assert len(observer_calls(controller)) == 1
    assert decisions(steps) == []
    assert result.findings[0].rule_id == "AI-uc14-len"


def test_stop_during_critic_skips_the_revision(ctx):
    index_invented_spec(ctx.store)
    stop = []

    class StoppingCritic(FakeChatProvider):
        def chat(self, *args):
            stop.append(True)
            return super().chat(*args)

    critic = StoppingCritic([call("critique", {"stance": "challenge", "reason": "Look again.", "citations": []})])
    controller = FakeChatProvider([*happy_turns(), observe(), observe("dispute"), decide()])
    steps = []
    result = run_roles(
        controller,
        critic,
        ctx,
        RunSettings(observer_budget=1),
        record=lambda kind, content, role, round: steps.append((kind, content, role, round)),
        stop_requested=lambda: bool(stop),
        think=False,
    )
    assert (result.status, result.error) == ("stopped", "stopped by the user")
    assert len(observer_calls(controller)) == 1
    (obs,) = observations(steps)
    assert (obs.assessment, obs.critique.stance) == ("agree", "challenge")
    assert decisions(steps) == []
    assert result.findings[0].rule_id == "AI-uc14-len"


def test_stop_before_the_critic_skips_it(ctx):
    index_invented_spec(ctx.store)
    critic = FakeChatProvider([call("critique", {"stance": "uphold", "reason": "Fine.", "citations": []})])
    controller = FakeChatProvider([*happy_turns(), observe(), decide()])
    steps = []
    result = run_roles(
        controller,
        critic,
        ctx,
        RunSettings(observer_budget=1),
        record=lambda kind, content, role, round: steps.append((kind, content, role, round)),
        stop_requested=lambda: len(observer_calls(controller)) > 0,
        think=False,
    )
    assert (result.status, result.error) == ("stopped", "stopped by the user")
    assert critic.calls == []
    (obs,) = observations(steps)
    assert obs.critique is None
