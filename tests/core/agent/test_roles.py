from janett_ai.core.agent.loop import START_MESSAGE
from janett_ai.core.agent.preplan import BRIEF_HEADING
from janett_ai.core.agent.roles import (
    EXPLANATION_CHARS,
    MAX_ROUNDS,
    NO_DECISION,
    NO_DISPUTE,
    NO_TRIAL,
    REASON_CHARS,
    ROUND_LIMIT,
    Decision,
    Observation,
    RunSettings,
    critic_unavailable,
    pick_packets,
    run_roles,
)
from janett_ai.core.provider import ChatTurn, FakeChatProvider, ProviderError
from tests.agent_turns import CITATIONS, call, expect, finish, happy_turns, index_invented_spec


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
    assert RunSettings().model_dump() == {"observer_budget": 8, "time_limit_s": 900}
    assert MAX_ROUNDS == 3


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
    _, steps, result = run(ctx, [expect(), *happy_turns(), observe("dispute"), decide()], observer_budget=1)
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
    controller, _, _ = run(ctx, [expect(), *happy_turns(), observe(), decide()], observer_budget=1)
    (call_,) = observer_calls(controller)
    prompt = call_[1][0]["content"]
    assert "[p1#1] Invented spec text for tests:" in prompt
    assert "- length: " in prompt


def test_observer_prompt_gives_only_this_packets_verdict(ctx):
    # The trial's detail describes the failing packets, so it would mislead the observer on a passing one.
    index_invented_spec(ctx.store)
    controller, _, _ = run(ctx, [expect(), *happy_turns(), observe(), decide()], observer_budget=1)
    (call_,) = observer_calls(controller)
    prompt = call_[1][0]["content"]
    assert "Trial result" not in prompt
    assert "The rule's verdict on this packet: " in prompt


def test_unflagged_packet_outcome_is_pass(ctx, planted):
    index_invented_spec(ctx.store)
    _, steps, _ = run(ctx, [expect(), *happy_turns(), observe(), observe(), decide()], observer_budget=2)
    first, second = observations(steps)
    assert (first.packet, first.outcome) == (planted[0].packets[0], "fail")
    assert second.outcome == "pass"


def test_observation_with_invalid_quote_is_unsupported(ctx):
    index_invented_spec(ctx.store)
    bad = [{"chunk_id": "p1#1", "quote": "words that the passage never says"}]
    _, steps, result = run(
        ctx, [expect(), *happy_turns(), observe("dispute", citations=bad), decide()], observer_budget=1
    )
    (obs,) = observations(steps)
    assert obs.assessment == "unsupported"
    assert "Quote not found in DIS p. 1" in obs.explanation
    assert [c.status for c in obs.citations] == ["invalid"]
    assert result.findings[0].status == "confirmed"


def test_observation_citing_an_unretrieved_passage_is_unsupported(ctx):
    index_invented_spec(ctx.store)
    other = [{"chunk_id": "p9#1", "quote": "anything"}]
    _, steps, _ = run(ctx, [expect(), *happy_turns(), observe(citations=other), decide()], observer_budget=1)
    (obs,) = observations(steps)
    assert obs.assessment == "unsupported"
    assert "p9#1" in obs.explanation


def test_observation_naming_missing_field_is_unsupported(ctx):
    index_invented_spec(ctx.store)
    _, steps, _ = run(ctx, [expect(), *happy_turns(), observe(fields=["no_such_field"]), decide()], observer_budget=1)
    (obs,) = observations(steps)
    assert obs.assessment == "unsupported"
    assert "no_such_field" in obs.explanation


def test_critic_challenge_triggers_one_revision(ctx):
    index_invented_spec(ctx.store)
    critic = FakeChatProvider([call("critique", {"stance": "challenge", "reason": "Look again.", "citations": []})])
    turns = [expect(), *happy_turns(), observe("agree"), observe("dispute"), decide()]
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
    controller, steps, _ = run(ctx, [expect(), *happy_turns(), observe(), decide()], critic=critic, observer_budget=1)
    (obs,) = observations(steps)
    assert (obs.assessment, obs.initial, obs.critique.stance) == ("agree", None, "uphold")
    assert [c.status for c in obs.critique.citations] == ["verified"]
    assert len(observer_calls(controller)) == 1


def test_critic_skips_agreement_on_unflagged_packet(ctx):
    index_invented_spec(ctx.store)
    critic = FakeChatProvider([call("critique", {"stance": "uphold", "reason": "Fine.", "citations": []})])
    _, steps, _ = run(ctx, [expect(), *happy_turns(), observe(), observe(), decide()], critic=critic, observer_budget=2)
    first, second = observations(steps)
    assert first.critique is not None and second.critique is None
    assert len(critic.calls) == 1


def test_no_critic_means_no_critique(ctx):
    index_invented_spec(ctx.store)
    _, steps, _ = run(ctx, [expect(), *happy_turns(), observe("dispute"), decide()], observer_budget=1)
    (obs,) = observations(steps)
    assert obs.critique is None


SECOND_ROUND = [
    call("trial_run", {"rule_id": "AI-uc14-len"}),
    finish([{"rule_id": "AI-uc14-len", "explanation": "still bad"}], summary="round two"),
]


def test_no_dispute_ends_after_one_round_even_if_the_controller_revises(ctx):
    index_invented_spec(ctx.store)
    turns = [expect(), *happy_turns(), observe("agree"), decide("revise_rule", "Try again."), *SECOND_ROUND]
    controller, steps, result = run(ctx, turns, observer_budget=1)
    assert result.status == "done"
    (decision,) = decisions(steps)
    assert (decision.round, decision.action, decision.final) == (1, "revise_rule", True)
    assert decision.reason == f"Try again. {NO_DISPUTE}"
    assert {r for *_, r in steps} == {1}
    assert sum(1 for c in controller.calls if "finish" in c[2]) == 3  # round 1 only; SECOND_ROUND is never asked for
    assert result.summary == "done"


def test_unsupported_dispute_doesnt_start_a_round(ctx):
    index_invented_spec(ctx.store)
    bad = [{"chunk_id": "p1#1", "quote": "words that the passage never says"}]
    turns = [expect(), *happy_turns(), observe("dispute", citations=bad), decide("rerun_observer", "Look again.")]
    _, steps, _ = run(ctx, turns, observer_budget=1)
    (decision,) = decisions(steps)
    assert (decision.action, decision.final) == ("rerun_observer", True)
    assert NO_DISPUTE in decision.reason


def test_verified_dispute_runs_a_second_round(ctx):
    index_invented_spec(ctx.store)
    turns = [
        expect(),
        *happy_turns(),
        observe("dispute"),
        decide("revise_rule", "The observer disputes packet 1."),
        expect(),
        *SECOND_ROUND,
        observe(),
        decide("revise_rule", "Try again."),
    ]
    controller, steps, result = run(ctx, turns, observer_budget=1)
    assert result.status == "done"
    assert [(d.round, d.action, d.final) for d in decisions(steps)] == [
        (1, "revise_rule", False),
        (2, "revise_rule", True),
    ]
    starts = [c[1][0]["content"] for c in controller.calls if len(c[1]) == 1 and "finish" in c[2]]
    assert len(starts) == 2
    assert starts[0].startswith(START_MESSAGE) and BRIEF_HEADING in starts[0]
    assert "The observer disputes packet 1." in starts[1] and BRIEF_HEADING in starts[1]
    assert (result.findings[0].note, result.summary) == ("still bad", "round two")
    assert {r for k, _, _, r in steps if k == "observation"} == {1, 2}
    (reason,) = [(c, r) for k, c, _, r in steps if k == "round"]
    assert reason[1] == 2
    assert (reason[0]["action"], reason[0]["reason"]) == ("revise_rule", "The observer disputes packet 1.")
    assert [d["packet"] for d in reason[0]["disputes"]] == [observations(steps)[0].packet]


def test_rounds_stop_at_the_cap(ctx):
    index_invented_spec(ctx.store)
    again = [observe("dispute"), decide("revise_rule", "Still disputed."), expect(), *SECOND_ROUND]
    turns = [expect(), *happy_turns(), *again, *again, observe("dispute"), decide("revise_rule", "Still.")]
    _, steps, result = run(ctx, turns, observer_budget=1)
    assert result.status == "done"
    assert MAX_ROUNDS == 3
    assert [(d.round, d.final) for d in decisions(steps)] == [(1, False), (2, False), (3, True)]
    assert [r for k, *_, r in steps if k == "round"] == [2, 3]
    assert decisions(steps)[-1].reason == f"Still. {ROUND_LIMIT}"


def test_round_three_without_a_dispute_says_why_it_ends(ctx):
    index_invented_spec(ctx.store)
    again = [observe("dispute"), decide("revise_rule", "Still disputed."), expect(), *SECOND_ROUND]
    turns = [expect(), *happy_turns(), *again, *again, observe("agree"), decide("revise_rule", "Try once more.")]
    _, steps, _ = run(ctx, turns, observer_budget=1)
    last = decisions(steps)[-1]
    assert (last.round, last.action, last.final) == (3, "revise_rule", True)
    assert last.reason == f"Try once more. {NO_DISPUTE}"


def test_rerun_observer_reviews_only_disputed_packets(ctx, planted):
    index_invented_spec(ctx.store)
    turns = [
        expect(),
        *happy_turns(),
        observe("dispute"),
        observe("agree"),
        decide("rerun_observer", "Check the dispute again."),
        observe("agree"),
        decide("accept"),
    ]
    controller, steps, _ = run(ctx, turns, observer_budget=2)
    round_two = [o for o in observations(steps) if o.round == 2]
    assert [o.packet for o in round_two] == [planted[0].packets[0]]
    assert sum(1 for c in controller.calls if "finish" in c[2]) == 3
    assert [(d.action, d.final) for d in decisions(steps)] == [("rerun_observer", False), ("accept", True)]


def test_junk_tool_calls_degrade_without_failing(ctx):
    index_invented_spec(ctx.store)
    junk = call("decide", {"action": "explode", "reason": "x"})
    turns = [expect(), *happy_turns(), ChatTurn(text="hmm"), ChatTurn(text="still hmm"), junk, junk]
    _, steps, result = run(ctx, turns, observer_budget=1)
    assert result.status == "done"
    (obs,) = observations(steps)
    assert obs.assessment == "error"
    (decision,) = decisions(steps)
    assert (decision.action, decision.reason, decision.final) == ("stop", NO_DECISION, True)
    assert NO_DECISION == "The controller gave no valid decision."


def test_observer_provider_error_is_an_error_observation(ctx):
    index_invented_spec(ctx.store)
    turns = [expect(), *happy_turns(), ProviderError(message="connection refused"), decide()]
    _, steps, result = run(ctx, turns, observer_budget=1)
    (obs,) = observations(steps)
    assert obs.assessment == "error" and "connection refused" in obs.explanation
    assert result.status == "done"


def test_budget_zero_skips_observer(ctx):
    index_invented_spec(ctx.store)
    controller, steps, result = run(ctx, [expect(), *happy_turns(), decide()], observer_budget=0)
    assert observations(steps) == []
    assert observer_calls(controller) == []
    assert [d.action for d in decisions(steps)] == ["accept"]
    assert result.status == "done"


def test_no_trial_run_skips_observer_and_stops(ctx):
    controller, steps, result = run(ctx, [expect(), finish()])
    assert result.status == "done"
    assert observations(steps) == []
    (decision,) = decisions(steps)
    assert (decision.action, decision.reason, decision.final) == ("stop", NO_TRIAL, True)
    assert NO_TRIAL == "No rule was trial-run, so there was nothing to observe."
    assert controller.calls[0][2] == []  # BAU's expectation turn offers no tools
    assert len(controller.calls) == 2


def test_stop_during_observer_keeps_finished_observations(ctx):
    index_invented_spec(ctx.store)
    controller = FakeChatProvider([expect(), *happy_turns(), observe(), observe(), decide()])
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
    controller = FakeChatProvider([expect(), *happy_turns(), observe(), decide()])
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
    _, steps, result = run(
        ctx, [expect(), *happy_turns(), observe("dispute", citations=odd), decide()], observer_budget=1
    )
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
    _, steps, result = run(ctx, [expect(), *happy_turns(), observe("dispute"), decide()], observer_budget=1)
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
    _, steps, result = run(ctx, [expect(), *happy_turns(), observe(), decide()], critic=critic, observer_budget=1)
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
    _, steps, result = run(ctx, [expect(), *happy_turns(), observe()], observer_budget=1)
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
    _, steps, result = run(ctx, [expect(), *happy_turns()], observer_budget=1)
    assert result.status == "done"
    assert result.findings[0].rule_id == "AI-uc14-len"
    assert observations(steps) == []
    (decision,) = decisions(steps)
    assert (decision.action, decision.final) == ("stop", True)
    assert "RuntimeError: search broke" in decision.reason


def test_time_limit_during_observer_stops_before_the_next_packet(ctx):
    index_invented_spec(ctx.store)
    controller = FakeChatProvider([expect(), *happy_turns(), observe(), observe(), decide()])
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
    controller = FakeChatProvider([expect(), *happy_turns(), observe(), observe("dispute"), decide()])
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
    controller = FakeChatProvider([expect(), *happy_turns(), observe(), decide()])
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


def test_rerun_observer_round_skips_preplan(ctx):
    index_invented_spec(ctx.store)
    turns = [
        expect(),
        *happy_turns(),
        observe("dispute"),
        decide("rerun_observer", "Check the dispute again."),
        observe("agree"),
        decide("accept"),
    ]
    controller, steps, result = run(ctx, turns, observer_budget=1)
    assert result.status == "done"
    assert sum(1 for c in controller.calls if c[2] == []) == 1  # only round 1 asks for BAU's expectation
    starts = [(c["component"], r) for k, c, _, r in steps if k == "component_start"]
    assert ("monitoring", 1) in starts and ("monitoring", 2) not in starts
    assert ("bau", 2) in starts  # BAU still reviews in round 2


def test_bau_failure_keeps_findings(ctx):
    index_invented_spec(ctx.store)
    turns = [
        expect(),
        *happy_turns(),
        observe("dispute"),
        decide("revise_rule", "The observer disputes packet 1."),
        ProviderError(message="connection refused"),  # round 2's expectation turn
        ProviderError(message="still refused"),  # round 2's controller loop
    ]
    controller, steps, result = run(ctx, turns, observer_budget=1)
    assert (result.status, result.error) == ("failed", "still refused")
    assert [(f.rule_id, f.note) for f in result.findings] == [("AI-uc14-len", "bad length")]
    (error,) = [(c, r) for k, c, _, r in steps if k == "component_error"]
    assert (error[0]["component"], error[1]) == ("bau", 2)
    assert "connection refused" in error[0]["message"]
    second_start = controller.calls[-1][1][0]["content"]
    assert "Monitoring, capture summary" in second_start and "BAU, what to expect" not in second_start


def test_components_mark_preplan_execution_and_review(ctx):
    index_invented_spec(ctx.store)
    _, steps, _ = run(ctx, [expect(), *happy_turns(), observe(), decide()], observer_budget=1)
    marks = [(k.removeprefix("component_"), c["component"], role) for k, c, role, _ in steps if k.startswith("comp")]
    assert marks == [
        ("start", "monitoring", "controller"),
        ("end", "monitoring", "controller"),
        ("start", "rag", "controller"),
        ("end", "rag", "controller"),
        ("start", "bau", "controller"),
        ("end", "bau", "controller"),
        ("start", "execution", "controller"),
        ("end", "execution", "controller"),
        ("start", "bau", "observer"),
        ("end", "bau", "observer"),
    ]


def test_stop_during_preplan_skips_the_controller(ctx):
    steps = []
    controller = FakeChatProvider([expect(), *happy_turns()])
    result = run_roles(
        controller,
        None,
        ctx,
        RunSettings(),
        record=lambda kind, content, role, round: steps.append((kind, content, role, round)),
        stop_requested=lambda: any(k == "evidence" for k, *_ in steps),
        think=False,
    )
    assert (result.status, result.error) == ("stopped", "stopped by the user")
    assert controller.calls == []
    assert "component_start" not in [k for k, c, *_ in steps if c.get("component") == "bau"]


def test_finish_without_the_checklist_is_refused_until_every_clause_is_covered(ctx):
    index_invented_spec(ctx.store)
    checklist = expect("Clauses:\nC1: The length counts every octet.\nC2: The version is 7.\nCompliant packets.")
    covered = [
        {"clause": "C1", "rule_id": "AI-uc14-len"},
        {"clause": "C2", "reason": "No rule kind checks the version here."},
    ]
    found = [{"rule_id": "AI-uc14-len", "explanation": "bad length"}]
    turns = [
        checklist,
        *happy_turns(),  # its finish leaves the clauses out, so it's refused
        call("finish", {"findings": found, "summary": "done", "clauses": covered}),
        observe(),
        decide(),
    ]
    controller, steps, result = run(ctx, turns, observer_budget=1)
    finishes = [c["result"] for k, c, _, _ in steps if k == "tool" and c["name"] == "finish"]
    assert "Not covered: C1" in finishes[0]["error"] and "C2" in finishes[0]["error"]
    assert finishes[1] == {"accepted": 1, "clauses": 2}
    assert result.status == "done" and len(result.findings) == 1
    assert "C2: The version is 7." in controller.calls[1][1][0]["content"]


class Logged(FakeChatProvider):
    """A scripted provider that writes `who` to a shared log on each call, so tests can see the call order."""

    def __init__(self, turns, who, log):
        super().__init__(turns)
        self.who, self.log = who, log

    def chat(self, system, messages, tools, think):
        if tools and tools[0].name in ("observe", "critique"):
            self.log.append(self.who)
        return super().chat(system, messages, tools, think)


def test_the_round_batches_calls_by_model(ctx):
    index_invented_spec(ctx.store)
    log = []
    challenge = call("critique", {"stance": "challenge", "reason": "Look again.", "citations": []})
    uphold = call("critique", {"stance": "uphold", "reason": "Fine.", "citations": []})
    critic = Logged([challenge, uphold, challenge], "critic", log)
    turns = [expect(), *happy_turns(), *[observe("dispute")] * 3, observe("agree"), observe("agree"), decide()]
    controller = Logged(turns, "observer", log)
    steps = []
    run_roles(
        controller,
        critic,
        ctx,
        RunSettings(observer_budget=3),
        record=lambda kind, content, role, round: steps.append((kind, content, role, round)),
        think=False,
    )
    assert log == ["observer"] * 3 + ["critic"] * 3 + ["observer"] * 2
    first, second, third = observations(steps)
    assert (first.assessment, first.initial["assessment"], first.critique.stance) == ("agree", "dispute", "challenge")
    assert (second.assessment, second.initial, second.critique.stance) == ("dispute", None, "uphold")
    assert (third.assessment, third.initial["assessment"]) == ("agree", "dispute")
    assert first.initial.get("critique") is None


def test_a_halt_during_critiques_records_every_observation(ctx):
    index_invented_spec(ctx.store)
    critic = FakeChatProvider([call("critique", {"stance": "uphold", "reason": "Fine.", "citations": []})] * 3)
    turns = [expect(), *happy_turns(), *[observe("dispute")] * 3, decide()]
    stop = lambda: len(critic.calls) >= 1  # stops once the first critique is in
    _, steps, result = run(ctx, turns, critic=critic, stop_requested=stop, observer_budget=3)
    assert result.status == "stopped"
    recorded = observations(steps)
    assert len(recorded) == 3
    assert [o.critique is not None for o in recorded] == [True, False, False]


class Refusing(FakeChatProvider):
    """A critic whose every call is refused, the way a hot GPU gate refuses to load a model."""

    def chat(self, system, messages, tools, think):
        raise ProviderError(raw="", message='Ollama returned HTTP 503: {"error":"GPU at 65C: too hot to load a model"}')


def test_a_refused_critic_says_so_on_each_observation(ctx):
    index_invented_spec(ctx.store)
    _, steps, result = run(ctx, [expect(), *happy_turns(), observe(), decide()], critic=Refusing([]), observer_budget=1)
    (obs,) = observations(steps)
    assert obs.critique is None
    assert obs.critique_error == "GPU at 65C: too hot to load a model"
    assert result.status == "done"


def test_critic_unavailable_keeps_a_plain_reason():
    assert (
        critic_unavailable("No valid `critique` call: Call `critique`.") == "No valid `critique` call: Call `critique`."
    )


class Warm(FakeChatProvider):
    def __init__(self, turns, small_lane):
        super().__init__(turns)
        self.small_lane, self.warmed = small_lane, 0

    def keep_warm(self):
        self.warmed += 1


def test_only_a_small_lane_critic_is_kept_loaded(ctx, monkeypatch):
    index_invented_spec(ctx.store)
    small = Warm([call("critique", {"stance": "uphold", "reason": "Fine.", "citations": []})], small_lane=True)
    run(ctx, [expect(), *happy_turns(), observe(), decide()], critic=small, observer_budget=1)
    assert small.warmed >= 1  # loaded at the start of the run
    big = Warm([call("critique", {"stance": "uphold", "reason": "Fine.", "citations": []})], small_lane=False)
    run(ctx, [expect(), *happy_turns(), observe(), decide()], critic=big, observer_budget=1)
    assert big.warmed == 0


def test_the_warmer_stops_when_the_run_ends(ctx):
    import threading

    index_invented_spec(ctx.store)
    small = Warm([call("critique", {"stance": "uphold", "reason": "Fine.", "citations": []})], small_lane=True)
    run(ctx, [expect(), *happy_turns(), observe(), decide()], critic=small, observer_budget=1)
    for t in threading.enumerate():
        if t.name == "model-warmer":
            t.join(timeout=2)
            assert not t.is_alive()


def test_the_observer_model_reviews_packets_instead_of_the_controller(ctx):
    index_invented_spec(ctx.store)
    controller = FakeChatProvider([expect(), *happy_turns(), decide()])
    observer = FakeChatProvider([observe()])
    steps = []
    result = run_roles(
        controller,
        None,
        ctx,
        RunSettings(observer_budget=1),
        record=lambda kind, content, role, round: steps.append((kind, content, role, round)),
        observer=observer,
    )
    assert result.status == "done"
    assert observer_calls(observer) and not observer_calls(controller)
    assert observations(steps)[0].assessment == "agree"


def test_a_model_two_roles_share_is_warmed_once(ctx):
    index_invented_spec(ctx.store)
    small = Warm([observe(), call("critique", {"stance": "uphold", "reason": "Fine.", "citations": []})], True)
    small.name = "ollama:small"
    calls = []
    small.keep_warm = lambda: calls.append(1)
    controller = FakeChatProvider([expect(), *happy_turns(), decide()])
    run_roles(controller, small, ctx, RunSettings(observer_budget=1), record=lambda *a: None, observer=small)
    assert len(calls) == 1  # one warm-up at the start of a short run, not one per role


def test_every_role_reads_the_style_skill(ctx):
    index_invented_spec(ctx.store)
    ctx.style = "Write short sentences."
    critic = FakeChatProvider([call("critique", {"stance": "uphold", "reason": "Fine.", "citations": []})])
    controller, _, _ = run(ctx, [expect(), *happy_turns(), observe(), decide()], critic=critic, observer_budget=1)
    systems = [c[0] for c in controller.calls] + [c[0] for c in critic.calls]
    assert systems and all(s.endswith("\n\nWrite short sentences.") for s in systems)


def test_long_prose_is_cut_at_a_sentence_end(ctx):
    index_invented_spec(ctx.store)
    long = "The length is wrong. " + "It counts octets twice. " * 20
    reason = "Fine. " * 60
    critic = FakeChatProvider([call("critique", {"stance": "uphold", "reason": reason, "citations": []})])
    turns = [expect(), *happy_turns(), observe(explanation=long), decide(reason=reason)]
    _, steps, _ = run(ctx, turns, critic=critic, observer_budget=1)
    (obs,) = observations(steps)
    assert len(obs.explanation) <= EXPLANATION_CHARS and obs.explanation.endswith(".")
    assert obs.explanation.startswith("The length is wrong.")
    assert len(obs.critique.reason) <= REASON_CHARS and obs.critique.reason.endswith(".")
    assert len(decisions(steps)[0].reason) <= REASON_CHARS
    assert obs.citations[0].quote == CITATIONS[0]["quote"]  # quotes are never cut
