"""The observer, the critic, and the controller's rounds around the agent loop.

The controller is the agent loop in `loop.py`. Before it plans, the pre-planning phase in `preplan.py` briefs it.
After each of its rounds, the observer reviews packets one at a time against the rules the controller trial-ran, the
critic upholds or challenges those observations, and the controller decides what happens next. Observations explain
verdicts. They never change a verdict, a finding, or a score (D48).

Rounds are automatic (D49): a run stops after one round unless the observer disputes a verdict with a verified
citation, and it runs at most `MAX_ROUNDS` rounds.
"""

import json
import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from janett_ai.core.agent.loop import PROTOCOL_NAMES, TIME_LIMIT_S, AgentResult, first_message, run_agent
from janett_ai.core.agent.loop import _parse_arguments as parse_arguments
from janett_ai.core.agent.preplan import pre_plan
from janett_ai.core.agent.tools import AgentContext, fit_prose, styled
from janett_ai.core.chunks import Chunk
from janett_ai.core.citations import ResolvedCitation, cite_chunk
from janett_ai.core.provider import ChatProvider, ProviderError, ToolSpec
from janett_ai.core.rules.evaluate import referenced_fields
from janett_ai.core.rules.model import Rule, Verdict
from janett_ai.core.score import Finding
from janett_ai.core.search import search_passages

_log = logging.getLogger(__name__)
# Under the gate's 30-second unload, with room for a slow request.
KEEP_WARM_S = 15
OBSERVER_PASSAGES = 4
MAX_ROUNDS = 3
NO_DISPUTE = "The run ends here, because the observer disputed no verdict with a verified citation."
ROUND_LIMIT = f"The run ends here, because it reached the limit of {MAX_ROUNDS} rounds."
NO_TRIAL = "No rule was trial-run, so there was nothing to observe."
NO_DECISION = "The controller gave no valid decision."
NO_OBSERVATION = "The observer gave no observation."
OBSERVER_FAILED = "The observer couldn't start:"
DECISION_FAILED = "The controller's decision failed:"
STOPPED = "stopped by the user"
TIME_UP = "time limit reached"
# Prose limits for the observer, critic, and controller (D86). Longer text is cut at a sentence end.
EXPLANATION_CHARS = 300
REASON_CHARS = 200

Record = Callable[[str, dict, str, int], None]


class RunSettings(BaseModel):
    """How much work an agent run may do. `time_limit_s` covers the whole run.

    Rounds aren't a setting: a run adds a round only for a verified-citation dispute, up to `MAX_ROUNDS` (D49).
    """

    observer_budget: int = 8
    time_limit_s: float = 900


class Critique(BaseModel):
    stance: Literal["uphold", "challenge"]
    reason: str
    citations: list[ResolvedCitation] = []


class Observation(BaseModel):
    """The observer's review of one rule's verdict on one packet.

    `outcome` is the rule's verdict on the packet. `initial` holds the first answer when a challenge revised it.
    """

    round: int
    packet: int
    rule_id: str
    rule_version: int
    outcome: Literal["fail", "pass", "not_evaluated"]
    assessment: Literal["agree", "dispute", "unsupported", "error"]
    explanation: str
    citations: list[ResolvedCitation] = []
    fields: list[str] = []
    initial: dict | None = None
    critique: Critique | None = None
    critique_error: str | None = None  # why the critic couldn't check this observation (D83)


class Decision(BaseModel):
    """The controller's choice after a round. `final` is true when the run ends here."""

    round: int
    action: Literal["accept", "revise_rule", "rerun_observer", "stop"]
    reason: str
    final: bool


_CITATIONS = {
    "type": "array",
    "description": "Passages that back your answer. Each names a chunk_id from the prompt and a quote copied exactly.",
    "items": {
        "type": "object",
        "properties": {"chunk_id": {"type": "string"}, "quote": {"type": "string"}},
        "required": ["chunk_id", "quote"],
    },
}

OBSERVE = ToolSpec(
    name="observe",
    description="Report your review of the packet: agree with the rule's verdict or dispute it.",
    parameters={
        "type": "object",
        "properties": {
            "assessment": {"type": "string", "enum": ["agree", "dispute"]},
            "explanation": {
                "type": "string",
                "maxLength": EXPLANATION_CHARS,
                "description": f"One or two sentences, at most {EXPLANATION_CHARS} characters.",
            },
            "citations": _CITATIONS,
            "fields": {
                "type": "array",
                "items": {"type": "string"},
                "description": "The record fields your answer relies on.",
            },
        },
        "required": ["assessment", "explanation", "citations", "fields"],
    },
)
CRITIQUE = ToolSpec(
    name="critique",
    description="Uphold the observation, or challenge it with a reason.",
    parameters={
        "type": "object",
        "properties": {
            "stance": {"type": "string", "enum": ["uphold", "challenge"]},
            "reason": {
                "type": "string",
                "maxLength": REASON_CHARS,
                "description": f"One or two sentences, at most {REASON_CHARS} characters.",
            },
            "citations": _CITATIONS,
        },
        "required": ["stance", "reason"],
    },
)
DECIDE = ToolSpec(
    name="decide",
    description="Decide what happens after this round, with a reason.",
    parameters={
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["accept", "revise_rule", "rerun_observer", "stop"]},
            "reason": {
                "type": "string",
                "maxLength": REASON_CHARS,
                "description": f"One or two sentences, at most {REASON_CHARS} characters.",
            },
        },
        "required": ["action", "reason"],
    },
)

OBSERVER_SYSTEM = """You are a {protocol} conformance observer.
A deterministic rule already decided each packet's verdict. You review one packet and say whether you agree with
the rule's verdict on it or dispute it. Your answer explains the verdict; it never changes it.
Back your answer with the passages in the prompt: cite a chunk_id and copy the quote exactly.
Name only record fields that the packet has.
Call `observe` with your answer."""

CRITIC_SYSTEM = """You are a {protocol} conformance critic.
An observer reviewed one packet against a rule's verdict. Check the observation against the packet record and the
passages in the prompt. Uphold it when they support it. Challenge it, with a reason, when they don't.
Call `critique` with your answer."""

DECIDE_SYSTEM = """You are the controller of a {protocol} conformance check.
You trial-ran rules, and an observer reviewed packets against their verdicts. Decide what happens next:
- accept: the findings stand, and the run ends.
- revise_rule: revise the rule in a new round, and the observer reviews again.
- rerun_observer: the observer reviews the disputed packets again.
- stop: end the run.
A new round runs only when the observer disputed a verdict with a verified citation.
Call `decide` with the action and a reason."""


@dataclass
class _Target:
    """A rule's latest trial verdict and the passages the observer reviews it with."""

    rule: Rule
    verdict: Verdict
    passages: list[Chunk]


def pick_packets(records: list[dict], flagged: list[int], budget: int) -> list[int]:
    """Picks up to `budget` packets: the flagged ones first, in index order, then evenly spaced unflagged ones."""
    if budget <= 0:
        return []
    flagged_set = set(flagged)
    picked = sorted(flagged_set)[:budget]
    remaining = budget - len(picked)
    unflagged = [r["index"] for r in records if r["index"] not in flagged_set]
    if remaining >= len(unflagged):
        return picked + unflagged
    return picked + [unflagged[i * len(unflagged) // remaining] for i in range(remaining)]


def run_roles(
    controller: ChatProvider,
    critic: ChatProvider | None,
    ctx: AgentContext,
    settings: RunSettings,
    record: Record,
    stop_requested: Callable[[], bool] = lambda: False,
    think: bool = False,
    clock: Callable[[], float] = time.monotonic,
    observer: ChatProvider | None = None,
) -> AgentResult:
    """Runs controller rounds, each followed by the observer, the critic, and the controller's decision.

    A round that runs the agent loop (the first, and each `revise_rule` round) starts with the pre-planning phase,
    whose brief joins the loop's start message. A round after the first starts with a `round` step that says why it
    runs. `record(kind, content, role, round)` stores each step. The findings come from the last controller loop that
    called `finish`; observations never edit them. `observer` reviews packets; without it, the controller does (D84).
    """
    start = clock()
    observer = observer or controller
    warmer = _Warmer(critic, observer)
    try:
        return _rounds(controller, observer, critic, ctx, settings, record, stop_requested, think, clock, start)
    finally:
        warmer.stop()


class _Warmer:
    """Keeps the critic and the observer loaded for the whole run (D83, D84).

    A GPU gate won't load a model while the GPU is hot, and the controller heats it, so these models load at the start,
    while the GPU is cooler, and get a request that generates nothing every `KEEP_WARM_S` seconds, so the gate never
    unloads them. Only small-lane models (`small_lane`) are kept loaded, since keeping a big one loaded would make the
    gate swap big models. Each model is warmed once, even when two roles share it. A failure is only logged: the
    role's call then fails and says why.
    """

    def __init__(self, *providers: ChatProvider | None):
        self._stopped = threading.Event()
        warms: dict[str, Callable[[], None]] = {}
        for provider in providers:
            warm = getattr(provider, "keep_warm", None)
            if callable(warm) and getattr(provider, "small_lane", False) is True:
                warms.setdefault(getattr(provider, "name", str(id(provider))), warm)
        self._thread = None
        if warms:
            self._thread = threading.Thread(
                target=self._run, args=(list(warms.values()),), name="model-warmer", daemon=True
            )
            self._thread.start()

    def _run(self, warms: list[Callable[[], None]]) -> None:
        while True:
            for warm in warms:
                try:
                    warm()
                except Exception as exc:  # noqa: BLE001 - a missed warm-up must never end the run
                    _log.warning("couldn't keep a model loaded: %s", _describe(exc))
            if self._stopped.wait(KEEP_WARM_S):
                return

    def stop(self) -> None:
        self._stopped.set()


def _rounds(
    controller: ChatProvider,
    observer: ChatProvider,
    critic: ChatProvider | None,
    ctx: AgentContext,
    settings: RunSettings,
    record: Record,
    stop_requested: Callable[[], bool],
    think: bool,
    clock: Callable[[], float],
    start: float,
) -> AgentResult:
    findings: list[Finding] = []
    summary = ""
    disputed: list[Observation] = []
    decision: Decision | None = None

    def halted() -> str | None:
        if stop_requested():
            return STOPPED
        if clock() - start > settings.time_limit_s:
            return TIME_UP
        return None

    def end(status: Literal["done", "failed", "stopped"], error: str | None = None) -> AgentResult:
        return AgentResult(status=status, findings=findings, summary=summary, error=error)

    for round_ in range(1, MAX_ROUNDS + 1):
        if decision is not None:
            record("round", _round_reason(round_, decision, disputed), "controller", round_)
        if decision is None or decision.action == "revise_rule":

            def step(kind: str, content: dict, r: int = round_) -> None:
                record(kind, content, "controller", r)

            brief = pre_plan(controller, ctx, step, halted, think)
            halt = halted()
            if halt is not None:
                return end("stopped", halt)
            message = first_message(ctx) if decision is None else _revise_message(round_, disputed, decision)
            ctx.findings = None
            result = run_agent(
                controller,
                ctx,
                record=step,
                stop_requested=stop_requested,
                time_limit_s=min(TIME_LIMIT_S, settings.time_limit_s - (clock() - start)),
                think=think,
                clock=clock,
                start_message=message if brief is None else f"{message}\n\n{brief}",
            )
            if ctx.findings is not None:
                findings, summary = ctx.findings, ctx.summary
            if result.status != "done":
                return end(result.status, result.error)
            if not ctx.trials:
                stop = Decision(round=round_, action="stop", reason=NO_TRIAL, final=True)
                record("decision", stop.model_dump(mode="json"), "controller", round_)
                return end("done")
        flagged = {p for f in findings for p in f.packets}
        if decision is None or decision.action == "revise_rule":
            packets = pick_packets(ctx.records, list(flagged), settings.observer_budget)
        else:  # rerun_observer reviews the disputed packets again
            packets = sorted({o.packet for o in disputed})
        if packets:
            record("component_start", {"component": "bau"}, "observer", round_)
        try:
            observations, halt = _run_observer(
                observer, critic, ctx, findings, packets, flagged, round_, record, halted, think
            )
        except Exception as exc:  # noqa: BLE001 - observations never cost the run its findings (D48)
            message = f"{OBSERVER_FAILED} {_describe(exc)}"
            record("component_error", {"component": "bau", "message": message}, "observer", round_)
            stop = Decision(round=round_, action="stop", reason=message, final=True)
            record("decision", stop.model_dump(mode="json"), "controller", round_)
            return end("done")
        if halt is None:
            halt = halted()
        if halt is not None:
            return end("stopped", halt)
        if packets:
            record("component_end", {"component": "bau"}, "observer", round_)
        disputed = verified_disputes(observations)
        try:
            decision = _decide(controller, ctx, round_, findings, observations, think)
        except Exception as exc:  # noqa: BLE001 - a broken decision ends the run but keeps its findings
            decision = Decision(round=round_, action="stop", reason=f"{DECISION_FAILED} {_describe(exc)}", final=True)
        # A decision to go on ends the run without a verified dispute, or at the round limit, and says why (D49).
        if decision.action in ("revise_rule", "rerun_observer") and (not disputed or decision.final):
            why = ROUND_LIMIT if disputed else NO_DISPUTE
            decision = decision.model_copy(update={"reason": f"{decision.reason} {why}".strip(), "final": True})
        record("decision", decision.model_dump(mode="json"), "controller", round_)
        if decision.final:
            break
    return end("done")


def verified_disputes(observations: list[Observation]) -> list[Observation]:
    """The observations that dispute a verdict with at least one verified citation, which mark it Disputed (D48)."""
    return [o for o in observations if o.assessment == "dispute" and any(c.status == "verified" for c in o.citations)]


def _round_reason(round_: int, decision: Decision, disputed: list[Observation]) -> dict:
    """The content of a `round` step: why round `round_` runs, with the disputes that triggered it."""
    return {
        "round": round_,
        "action": decision.action,
        "reason": decision.reason,
        "disputes": [
            {"packet": o.packet, "rule_id": o.rule_id, "rule_version": o.rule_version, "explanation": o.explanation}
            for o in disputed
        ],
    }


# The observer and the critic


def _run_observer(
    provider: ChatProvider,
    critic: ChatProvider | None,
    ctx: AgentContext,
    findings: list[Finding],
    packets: list[int],
    flagged: set[int],
    round_: int,
    record: Record,
    halted: Callable[[], str | None],
    think: bool,
) -> tuple[list[Observation], str | None]:
    """Reviews each packet against each target rule. Returns the observations, and why it halted early, if it did.

    The work is batched by model (D80): the observer reviews every packet, then the critic reviews every observation
    it should check, then the observer revises the challenged ones. A GPU gate that holds one big model at a time
    then swaps models twice per round, not twice per packet. Without a critic, each observation is recorded as soon
    as it's made; with one, all are recorded, in packet order, when the round's review ends or halts.
    """
    if not packets:
        return [], None
    targets = _targets(ctx, findings)
    by_index = {r["index"]: r for r in ctx.records}
    work: list[tuple[_Target, dict]] = [
        (target, by_index[packet]) for packet in packets if packet in by_index for target in targets
    ]
    observations: list[Observation] = []

    def done(halt: str | None) -> tuple[list[Observation], str | None]:
        if critic is not None:
            for obs in observations:
                record("observation", obs.model_dump(mode="json"), "observer", round_)
        return observations, halt

    for target, rec in work:
        halt = halted()
        if halt is not None:
            return done(halt)
        try:
            obs = _observe(provider, ctx, target, rec, round_, think)
        except Exception as exc:  # noqa: BLE001 - one bad answer costs one observation, not the run
            obs = _failed_observation(target, rec, round_, exc)
        if critic is None:
            record("observation", obs.model_dump(mode="json"), "observer", round_)
        observations.append(obs)
    if critic is None:
        return observations, None

    checked = [
        i
        for i, obs in enumerate(observations)
        if obs.assessment != "error" and (obs.assessment == "dispute" or obs.packet in flagged)
    ]
    challenged: list[int] = []
    for i in checked:
        halt = halted()
        if halt is not None:
            return done(halt)
        target, rec = work[i]
        critique = _critique(critic, ctx, target, rec, observations[i], think)
        if isinstance(critique, str):
            # Without a usable critique the observation stands, and says the check didn't happen (D83).
            observations[i] = observations[i].model_copy(update={"critique_error": critique})
            continue
        observations[i] = observations[i].model_copy(update={"critique": critique})
        if critique.stance != "uphold":
            challenged.append(i)
    for i in challenged:
        halt = halted()
        if halt is not None:
            return done(halt)
        target, rec = work[i]
        observations[i] = _revise(provider, ctx, target, rec, observations[i], think)
    return done(None)


def _describe(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


def _failed_observation(target: _Target, rec: dict, round_: int, exc: Exception) -> Observation:
    return Observation(
        round=round_,
        packet=rec["index"],
        rule_id=target.rule.id,
        rule_version=target.rule.version,
        outcome=_outcome(target, rec),
        assessment="error",
        explanation=f"{NO_OBSERVATION} {_describe(exc)}",
    )


def _targets(ctx: AgentContext, findings: list[Finding]) -> list[_Target]:
    """The rules behind the findings, or every trial-run rule when there are none, with their latest trials."""
    if findings:
        rule_ids = [f.rule_id for f in findings if f.rule_id]
    else:
        rule_ids = [rule_id for rule_id, _ in ctx.trials]
    targets = []
    for rule_id in dict.fromkeys(rule_ids):
        found = _latest_trial(ctx, rule_id)
        if found is not None:
            rule, verdict = found
            query = f"{ctx.requirement.title} {rule.title}"
            passages = search_passages(ctx.store, ctx.embedder, query, ctx.corpus, OBSERVER_PASSAGES)
            targets.append(_Target(rule, verdict, passages))
    return targets


def _latest_trial(ctx: AgentContext, rule_id: str) -> tuple[Rule, Verdict] | None:
    versions = [version for rid, version in ctx.trials if rid == rule_id]
    if not versions:
        return None
    version = max(versions)
    rule = ctx.proposed.get(rule_id)
    if rule is None or rule.version != version:
        rule = next(r for r in ctx.store.rules() if (r.id, r.version) == (rule_id, version))
    return rule, ctx.trials[(rule_id, version)]


def _outcome(target: _Target, rec: dict) -> Literal["fail", "pass", "not_evaluated"]:
    if rec["index"] in target.verdict.packets:
        return "fail"
    if any(rec.get(name) is None for name in referenced_fields(target.rule)):
        return "not_evaluated"
    return "pass"


def _packet_prompt(ctx: AgentContext, target: _Target, rec: dict) -> str:
    req, rule = ctx.requirement, target.rule
    fields = "\n".join(f"- {name}: {json.dumps(value, default=str)}" for name, value in rec.items())
    passages = "\n".join(f"[{c.chunk_id}] {' '.join(c.text.split())}" for c in target.passages)
    return (
        f"Requirement {req.id}: {req.title}\n{req.text}\n\n"
        f"Rule {rule.id} v{rule.version}: {rule.title}\n"
        f"Kind {rule.kind}, parameters {json.dumps(rule.params.model_dump())}\n"
        "\n"
        f"Packet {rec['index']}. The rule's verdict on this packet: {_outcome(target, rec)}.\n"
        f"Record fields:\n{fields}\n\n"
        f"Passages:\n{passages or '(Search found no passages, so nothing can be cited.)'}"
    )


def _observe(
    provider: ChatProvider, ctx: AgentContext, target: _Target, rec: dict, round_: int, think: bool, extra: str = ""
) -> Observation:
    system = styled(OBSERVER_SYSTEM.format(protocol=PROTOCOL_NAMES[ctx.protocol]), ctx)
    answer = _ask(provider, system, _packet_prompt(ctx, target, rec) + extra, OBSERVE, _observe_problem, think)
    base = {
        "round": round_,
        "packet": rec["index"],
        "rule_id": target.rule.id,
        "rule_version": target.rule.version,
        "outcome": _outcome(target, rec),
    }
    if isinstance(answer, str):
        return Observation(**base, assessment="error", explanation=f"{NO_OBSERVATION} {answer}")
    raw = answer.get("citations") or []
    citations = [cite_chunk(ctx.store, ctx.corpus, c["chunk_id"], c["quote"]) for c in raw]
    fields = answer.get("fields") or []
    assessment, explanation = answer["assessment"], fit_prose(answer.get("explanation", ""), EXPLANATION_CHARS)
    problem = _support_problem(target, rec, [c["chunk_id"] for c in raw], citations, fields)
    if problem is not None:
        assessment = "unsupported"
        explanation = f"{problem} The observer wrote: {explanation}" if explanation else problem
    return Observation(**base, assessment=assessment, explanation=explanation, citations=citations, fields=fields)


def _support_problem(
    target: _Target, rec: dict, chunk_ids: list[str], citations: list[ResolvedCitation], fields: list[str]
) -> str | None:
    """Says why an observation is unsupported, or returns None when its citations and fields check out."""
    retrieved = {c.chunk_id for c in target.passages}
    outside = [chunk_id for chunk_id in chunk_ids if chunk_id not in retrieved]
    if outside:
        return f"Citation {outside[0]} isn't one of the passages retrieved for this packet."
    missing = [name for name in fields if rec.get(name) is None]
    if missing:
        return f"Packet {rec['index']} has no value for field {missing[0]}."
    if not citations:
        return "The observation cites no passage."
    if not any(c.status == "verified" for c in citations):
        return "No citation checks out: " + "; ".join(f"{c.chunk_id}: {c.reason}" for c in citations) + "."
    return None


def _critique(
    critic: ChatProvider, ctx: AgentContext, target: _Target, rec: dict, obs: Observation, think: bool
) -> Critique | str:
    """Asks the critic about `obs`. Returns why there's no critique when the critic gives no usable answer or fails."""
    try:
        system = styled(CRITIC_SYSTEM.format(protocol=PROTOCOL_NAMES[ctx.protocol]), ctx)
        prompt = f"{_packet_prompt(ctx, target, rec)}\n\nThe observer's answer:\n{_summary(obs)}"
        reply = _ask(critic, system, prompt, CRITIQUE, _critique_problem, think)
        if isinstance(reply, str):
            _log.warning("the critic gave no usable critique on packet %s: %s", obs.packet, reply)
            return critic_unavailable(reply)
        raw = reply.get("citations") or []
        return Critique(
            stance=reply["stance"],
            reason=fit_prose(reply["reason"], REASON_CHARS),
            citations=[cite_chunk(ctx.store, ctx.corpus, c["chunk_id"], c["quote"]) for c in raw],
        )
    except Exception as exc:  # noqa: BLE001 - a broken critique leaves the observation as it is
        _log.exception("the critic failed on packet %s", obs.packet)
        return critic_unavailable(_describe(exc))


def critic_unavailable(reason: str) -> str:
    """Turns why a critic call failed into the words an observer card shows, with a gate's own message when it gave one."""
    found = re.search(r'"error"\s*:\s*"([^"]+)"', reason)
    return found.group(1) if found else reason


def _revise(
    provider: ChatProvider, ctx: AgentContext, target: _Target, rec: dict, obs: Observation, think: bool
) -> Observation:
    """Gives a challenged observation one revision. The revision keeps `obs`, without its critique, as `initial`.

    A broken revision keeps `obs` with its critique.
    """
    critique = obs.critique
    first = obs.model_copy(update={"critique": None})
    extra = (
        f"\n\nYour first answer:\n{_summary(first)}\n\nA critic challenged it: {critique.reason}\n"
        "Review the packet again and call `observe`."
    )
    try:
        revised = _observe(provider, ctx, target, rec, obs.round, think, extra)
    except Exception:  # noqa: BLE001 - a broken revision keeps the first answer with its critique
        _log.exception("the observer's revision failed on packet %s", obs.packet)
        return obs
    return revised.model_copy(update={"initial": first.model_dump(mode="json"), "critique": critique})


def _summary(obs: Observation) -> str:
    cited = [{"chunk_id": c.chunk_id, "quote": c.quote, "status": c.status} for c in obs.citations]
    return json.dumps(
        {"assessment": obs.assessment, "explanation": obs.explanation, "citations": cited, "fields": obs.fields}
    )


# The controller's decision


def _decide(
    provider: ChatProvider,
    ctx: AgentContext,
    round_: int,
    findings: list[Finding],
    observations: list[Observation],
    think: bool,
) -> Decision:
    system = styled(DECIDE_SYSTEM.format(protocol=PROTOCOL_NAMES[ctx.protocol]), ctx)
    reply = _ask(provider, system, _decision_prompt(round_, findings, observations), DECIDE, _decide_problem, think)
    if isinstance(reply, str):
        return Decision(round=round_, action="stop", reason=NO_DECISION, final=True)
    action = reply["action"]
    final = action in ("accept", "stop") or round_ >= MAX_ROUNDS
    return Decision(round=round_, action=action, reason=fit_prose(reply["reason"], REASON_CHARS), final=final)


def _decision_prompt(round_: int, findings: list[Finding], observations: list[Observation]) -> str:
    found = "\n".join(
        f"- {f.rule_id} v{f.rule_version}: {len(f.packets)} packets, {f.status}. {f.note}" for f in findings
    )
    counts: dict[str, int] = {}
    for o in observations:
        counts[o.assessment] = counts.get(o.assessment, 0) + 1
    tally = ", ".join(f"{n} {name}" for name, n in counts.items()) or "none"
    disputes = "\n".join(
        f"- Packet {o.packet}, rule {o.rule_id} v{o.rule_version} ({o.outcome}): {o.explanation}"
        for o in verified_disputes(observations)
    )
    left = MAX_ROUNDS - round_
    return (
        f"Round {round_} of at most {MAX_ROUNDS}. "
        + (
            f"Up to {left} more {'round' if left == 1 else 'rounds'} can run, only for a disputed verdict."
            if left
            else "This is the last round, so any action ends the run."
        )
        + f"\n\nFindings:\n{found or '(none)'}\n\nObservations: {tally}.\n\nDisputes:\n{disputes or '(none)'}"
    )


def _revise_message(round_: int, disputed: list[Observation], decision: Decision) -> str:
    """The first message of a controller round after `revise_rule`: the disputes and the reason for revising."""
    lines = [f"Round {round_}. You decided to revise the rule: {decision.reason}"]
    if disputed:
        lines.append("The observer disputes these verdicts:")
        lines += [
            f"- Packet {o.packet}, rule {o.rule_id} v{o.rule_version} ({o.outcome}): {o.explanation}" for o in disputed
        ]
    else:
        lines.append("The observer disputed no verdicts.")
    lines.append("Revise the rule if the disputes hold, trial-run it, and call finish.")
    return "\n".join(lines)


# Asking for one tool call


def _ask(
    provider: ChatProvider,
    system: str,
    prompt: str,
    tool: ToolSpec,
    problem_of: Callable[[dict], str | None],
    think: bool,
) -> dict | str:
    """Asks `provider` to call `tool`, with one nudge. Returns the call's arguments, or why there were none."""
    messages: list[dict] = [{"role": "user", "content": prompt}]
    problem = f"Call `{tool.name}` to give your answer."
    for _ in range(2):
        try:
            turn = provider.chat(system, messages, [tool], think)
        except ProviderError as exc:
            return f"The model call failed: {exc}"
        parsed = [(c, parse_arguments(c.arguments)) for c in turn.tool_calls]
        for call, args in parsed:
            if call.name != tool.name:
                continue
            problem = "arguments must be a JSON object" if args is None else problem_of(args)
            if problem is None:
                return args  # type: ignore[return-value]
            break
        else:
            problem = f"Call `{tool.name}` to give your answer."
        calls = [{"id": c.id, "name": c.name, "arguments": a if a is not None else {}} for c, a in parsed]
        messages.append({"role": "assistant", "content": turn.text, "tool_calls": calls})
        if calls:
            messages += [
                {"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": json.dumps({"error": problem})}
                for c in calls
            ]
        else:
            messages.append({"role": "user", "content": problem})
    return f"No valid `{tool.name}` call: {problem}"


def _citations_problem(raw: object) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(
        isinstance(c, dict) and isinstance(c.get("chunk_id"), str) and isinstance(c.get("quote"), str) for c in raw
    ):
        return "citations must be a list of {chunk_id, quote} objects with string values"
    return None


def _observe_problem(args: dict) -> str | None:
    if args.get("assessment") not in ("agree", "dispute"):
        return "assessment must be agree or dispute"
    if not isinstance(args.get("explanation", ""), str):
        return "explanation must be a string"
    fields = args.get("fields")
    if fields is not None and (not isinstance(fields, list) or not all(isinstance(f, str) for f in fields)):
        return "fields must be a list of field names"
    return _citations_problem(args.get("citations"))


def _critique_problem(args: dict) -> str | None:
    if args.get("stance") not in ("uphold", "challenge"):
        return "stance must be uphold or challenge"
    if not isinstance(args.get("reason"), str):
        return "reason must be a string"
    return _citations_problem(args.get("citations"))


def _decide_problem(args: dict) -> str | None:
    if args.get("action") not in ("accept", "revise_rule", "rerun_observer", "stop"):
        return "action must be accept, revise_rule, rerun_observer, or stop"
    if not isinstance(args.get("reason"), str):
        return "reason must be a string"
    return None
