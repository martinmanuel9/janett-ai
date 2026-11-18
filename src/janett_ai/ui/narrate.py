"""Plain-language narration of agent runs, for the AI Enabler screen.

Every headline comes from a fixed template, never from an extra model call. Text that the model wrote appears only as the card's reasoning. It also turns rules into sentences and builds the packet table's columns. This module returns plain dicts and strings, so it has no Dash dependency.
"""

import json
import re

from janett_ai.core.agent.components import COMPONENT_LABELS, component_for
from janett_ai.core.dis.pdu_types import PDU_TYPES, pdu_type
from janett_ai.core.labels import FIELD_LABELS, field_label  # noqa: F401  (FIELD_LABELS: re-exported)
from janett_ai.core.records import Protocol, fields_for

MAX_EVIDENCE = 10
MAX_RAW = 20_000
NO_GROUND_TRUTH = "This capture has no planted faults, so there's nothing to score against."
# A labeled IPv6 capture scores under one row that spans every IPv6 requirement.
LABELS_REQUIREMENT = "IP6.*"
LABELS_TITLE = "All IPv6 checks"
LABELS_NOTE = "The score comes from the CSV's labels, with unlabeled packets left out."
LABELS_SCOPE = (
    "The labels cover all five IPv6 checks. A check of one requirement can find only the packets that break it."
)


def labels_scope(usecase: str | None = None) -> str:
    """Says that a labeled capture's score spans every IPv6 check, so one requirement's check can't find them all.

    With an IPv6 `usecase`, the sentence names it.
    """
    if usecase and usecase.startswith("IP6."):
        return (
            f"The labels cover all five IPv6 checks. A check of {usecase} alone can find only the packets"
            f" that break {usecase}."
        )
    return LABELS_SCOPE


ACTOR_LABELS = {"ai": "AI proposes", "code": "Code decides", "human": "You approve", "data": "Input"}

# Architecture canvas

# What one counted step of each component is, as the canvas names it: "6 lookups".
COUNT_UNITS = {
    "monitoring": "read",
    "rag": "lookup",
    "bau": "review",
    "planning": "draft",
    "policies": "check",
    "execution": "trial run",
}
_TRANSITIONS = ("component_start", "component_end", "component_error")


def _detail(component: str, actor: str, what: str, inputs: str, outputs: str) -> dict:
    return {
        "title": COMPONENT_LABELS[component],
        "actor_label": ACTOR_LABELS[actor],
        "what": what,
        "inputs": inputs,
        "outputs": outputs,
    }


# What each component does, for the details card that shows when you select it on the canvas.
COMPONENT_DETAILS: dict[str, dict] = {
    "monitoring": _detail(
        "monitoring",
        "code",
        "Code reads the capture and summarizes it: how many packets, of which types, with which field values."
        " The agent's packet searches belong here too.",
        "The capture's decoded packets.",
        "A capture summary, and the packets each search finds.",
    ),
    "rag": _detail(
        "rag",
        "code",
        "Code retrieves the passages of the standard and the standard requirements that match the requirement,"
        " so the AI can cite them.",
        "The requirement, and the indexed standard when it is mounted.",
        "Passages and requirements, each with an ID to cite.",
    ),
    "bau": _detail(
        "bau",
        "ai",
        "Before planning, the AI states what it expects to see in the capture. After Execution, it reviews the"
        " rules' verdicts packet by packet, and agrees or disputes with citations. The Policy check reviews"
        " each observation and upholds or challenges it. BAU never changes a verdict, a finding, or a score.",
        "The capture summary, the retrieved passages, and the rules' verdicts.",
        "An expectation, and an observation for each reviewed packet. A dispute with a verified citation starts"
        " another round.",
    ),
    "planning": _detail(
        "planning",
        "ai",
        "The AI drafts rules from the brief that Monitoring, RAG Knowledge, and BAU wrote. After each round it"
        " decides to accept, revise the rule, re-run the observer, or stop.",
        "The skill, the brief, and the observations of the round before.",
        "Draft rules, and a decision for each round.",
    ),
    "policies": _detail(
        "policies",
        "code",
        "Code checks each draft rule before it runs: the rule kind and the fields must be ones the skill allows,"
        " and its citation must be verified against the standard.",
        "A draft rule and the skill.",
        "A pass or a reason the rule can't run.",
    ),
    "execution": _detail(
        "execution",
        "code",
        "Code trial-runs each draft rule over the capture and reports the packets it fails. A draft decides"
        " nothing until you approve it.",
        "A checked draft rule and the capture.",
        "A trial run: the packets checked, and the ones that fail.",
    ),
}


def step_component(step: dict) -> str:
    """Returns the AI Enabler component of an API agent step, deriving it for a step that doesn't carry one."""
    component = step.get("component")
    if isinstance(component, str) and component in COMPONENT_LABELS:
        return component
    content = step.get("content")
    return component_for(step.get("kind", ""), content if isinstance(content, dict) else {}, step.get("role", ""))


def _counted(step: dict, component: str) -> bool:
    """Says whether a step is one unit of its component's count: a read, a lookup, a review, and so on."""
    kind = step.get("kind")
    content = step.get("content") if isinstance(step.get("content"), dict) else {}
    name = content.get("name")
    match component:
        case "monitoring":
            return kind == "tool"
        case "rag":
            return kind in ("evidence", "tool")
        case "bau":
            return kind == "observation"
        case "planning":
            return kind == "tool" and name == "propose_rule"
        case "policies":
            return kind == "policy_check"
        case "execution":
            return kind == "tool" and name == "trial_run"
    return False


def canvas_state(steps: list[dict], status: str | None) -> dict:
    """Returns the `ArchitectureCanvas` props for a run's steps: `active`, `previous`, `done`, `failed`, `counts`.

    While the run is `running`, `active` is the component with a `component_start` and no later end. Planning and
    Policies record no transitions, so between components a running run is in Planning. `previous` is the component
    the run was in before `active`, for the beam. A component whose latest transition is an error is `failed`; one
    that ended, and Planning and Policies once they have steps, are `done`. `counts` holds each component's count
    with its unit, such as "6 lookups", for the components that have any.
    """
    last: dict[str, str] = {}  # the latest transition of each component
    started: list[str] = []  # the components with an open start, oldest first
    tallies: dict[str, int] = {}
    seen: set[str] = set()
    before: dict[str, str] = {}  # the component the run was in before each component's latest stretch
    current: str | None = None
    for step in steps:
        kind = step.get("kind")
        component = step_component(step)
        if kind in _TRANSITIONS:
            content = step.get("content") if isinstance(step.get("content"), dict) else {}
            component = content.get("component") if content.get("component") in COMPONENT_LABELS else component
            last[component] = kind
            if component in started:
                started.remove(component)
            if kind == "component_start":
                started.append(component)
        seen.add(component)
        if _counted(step, component):
            tallies[component] = tallies.get(component, 0) + 1
        if component != current:
            if current is not None:
                before[component] = current
            current = component
    active = None
    if status == "running" and steps:
        active = started[-1] if started else "planning"
    previous = None
    if active is not None:
        previous = current if current != active else before.get(active)
    failed = [c for c in COMPONENT_LABELS if last.get(c) == "component_error" and c != active]
    done = [
        c
        for c in COMPONENT_LABELS
        if c != active
        and c not in failed
        and (last.get(c) == "component_end" or (c in ("planning", "policies") and c in seen))
    ]
    counts = {c: _plural(tallies[c], COUNT_UNITS[c]) for c in COMPONENT_LABELS if tallies.get(c)}
    return {"active": active, "previous": previous, "done": done, "failed": failed, "counts": counts}


# Step narration


def _first_line(text: object) -> str:
    lines = str(text).strip().splitlines()
    return lines[0] if lines else ""


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


# How a packet search's filter reads in a headline. The symbols cover a model that writes them instead.
_MATCH_PHRASES = {
    "eq": "equals",
    "ne": "doesn't equal",
    "lt": "is less than",
    "gt": "is greater than",
    "in": "is one of",
    "==": "equals",
    "!=": "doesn't equal",
    "<": "is less than",
    ">": "is greater than",
}


def _condition(c: dict) -> str:
    """Reads one filter, such as `{field: protocol_version, op: eq, value: 6}`, as "protocol version equals 6"."""
    field, op = str(c.get("field", "")), str(c.get("op", ""))
    return f"{_inline(field)} {_MATCH_PHRASES.get(op, op)} {_value(c.get('value'))}"


def _conditions(arguments: dict) -> str:
    where = arguments.get("where")
    if not isinstance(where, list) or not where:
        return "all packets"
    return " and ".join(_condition(c) for c in where if isinstance(c, dict))


def _packets(result: dict) -> list:
    if isinstance(result.get("packets"), list):
        return result["packets"]
    rows = result.get("rows")
    return [r["index"] for r in rows if isinstance(r, dict) and "index" in r] if isinstance(rows, list) else []


def _citations(result: dict) -> list[dict]:
    """Cites each spec passage by its source, such as "RFC 8200 §3" or "DIS p. 12".

    Runs from before passages returned `excerpts`, cited as an RFC section or a page of the DIS standard.
    """
    cited = [
        {"label": "Source", "value": str(p["source"])}
        for p in result.get("passages") or []
        if isinstance(p, dict) and p.get("source")
    ]
    for excerpt in result.get("excerpts") or []:
        page = excerpt.get("page") if isinstance(excerpt, dict) else None
        if isinstance(page, str):
            cited.append({"label": "Source", "value": f"RFC {page}"})
        elif isinstance(page, int):
            cited.append({"label": "Page", "value": str(page)})
    return cited


def _chips(packets: list, arguments: dict, result: dict) -> list[dict]:
    """Builds the evidence chips. The packet chips take the room that the other chips leave, and then say how many more."""
    named: list[str] = []
    for condition in arguments.get("where") or []:
        if isinstance(condition, dict) and condition.get("field") not in named:
            named.append(condition.get("field"))
    for field in arguments.get("fields") or []:
        if field not in named:
            named.append(field)
    others = [{"label": "Field", "value": str(f)} for f in named]
    if "rule_id" in result:
        others.append({"label": "Rule", "value": str(result["rule_id"])})
    elif isinstance(arguments.get("rule_id"), str) and "outcome" in result:
        others.append({"label": "Rule", "value": arguments["rule_id"]})
    if "outcome" in result:
        others.append({"label": "Outcome", "value": str(result["outcome"]).replace("_", " ")})
    others.extend(_citations(result))
    others = others[: MAX_EVIDENCE - 1] if packets else others[:MAX_EVIDENCE]
    room = MAX_EVIDENCE - len(others)
    shown = packets[: room - 1] if len(packets) > room else packets
    chips = [{"label": "Packet", "value": str(p)} for p in shown]
    if len(packets) > len(shown):
        chips.append({"label": "Packets", "value": f"+{len(packets) - len(shown)} more"})
    return [*chips, *others][:MAX_EVIDENCE]


def _tool_headline(name: str, arguments: dict, result: dict) -> str:
    if "error" in result:
        return f"{name} returned an error: {_first_line(result['error'])}"
    if name == "list_requirements":
        target = result.get("target") or {}
        return f"Read the target requirement: {target.get('id')}, {target.get('title')}"
    if name == "capture_summary":
        label, count = (
            ("IPv6", result.get("ipv6_packets")) if "ipv6_packets" in result else ("DIS", result.get("dis_packets"))
        )
        return f"Looked at the capture: {count} {label} packets from {len(result.get('senders') or [])} senders"
    if name == "query_packets":
        return f"Searched the packets: {result.get('matched')} match {_conditions(arguments)}"
    if name == "search_spec":
        if result.get("note") and not result.get("excerpts") and not result.get("passages"):
            if "RFC" in str(result["note"]):
                return "Tried to search the IPv6 RFCs, but they aren't indexed yet"
            return "Tried to search the DIS standard, but it isn't mounted"
        if "passages" in result:
            passages = [p for p in result["passages"] or [] if isinstance(p, dict)]
            rfc = any(str(p.get("source", "")).startswith("RFC") for p in passages)
            source = "the IPv6 RFCs" if rfc else "the DIS standard"
            return f"Searched {source} for “{arguments.get('query', '')}”: {_plural(len(passages), 'passage')}"
        found = len(result.get("excerpts") or [])
        sections = [str(e.get("page")) for e in result.get("excerpts") or [] if isinstance(e.get("page"), str)]
        source = "the IPv6 RFCs" if sections else "the DIS standard"
        return f"Searched {source} for “{arguments.get('query', '')}”: {_plural(found, 'excerpt')}"
    if name == "propose_rule":
        title = (arguments.get("rule") or {}).get("title", "")
        return f"Proposed rule {result.get('rule_id')}: {title}"
    if name == "trial_run":
        rule_id = arguments.get("rule_id")
        checked, failed = result.get("checked"), result.get("failed")
        skipped = not_evaluated(result.get("not_evaluated"), result.get("detail"))
        if result.get("outcome") == "not_evaluated":
            return f"Tested {rule_id}: it checked no packet; {skipped}"
        if result.get("outcome") == "pass":
            if skipped:
                return f"Tested {rule_id}: it passed on all {checked} packets it checked; {skipped}"
            return f"Tested {rule_id}: it passed on all {checked} packets"
        tested = f"Tested {rule_id}: it failed on {failed} of {checked} packets"
        return f"{tested}; {skipped}" if skipped else tested
    if name == "finish":
        count = result.get("accepted") or 0
        done = f"Finished with {_plural(count, 'finding')}" if count else "Finished with no findings"
        clauses = result.get("clauses")
        if not clauses:
            return done
        unsure = result.get("inconclusive") or 0
        flagged = f"; {_plural(unsure, 'failing rule')} it didn't report became inconclusive" if unsure else ""
        return f"{done}, covering {_plural(clauses, 'clause')}{flagged}"
    return f"Ran {name}"


def _raw(content: object) -> str:
    return json.dumps(content, indent=2, default=str)[:MAX_RAW]


_CARD_KINDS = {"evidence": "tool", "expectation": "model", "component_error": "error"}


def narrate_step(step: dict) -> dict:
    """Turns one API agent step into a `StepTimeline` item."""
    content = step.get("content") or {}
    card = {
        "key": str(step["step"]),
        # `StepTimeline` draws three kinds: the pre-planning steps borrow the look of the nearest one.
        "kind": _CARD_KINDS.get(step["kind"], step["kind"]),
        "headline": "",
        "actor": None,
        "reasoning": None,
        "evidence": [],
        "raw": _raw(content),
    }
    if step["kind"] == "model":
        calls = content.get("tool_calls") or []
        card["actor"] = "ai"
        card["headline"] = (
            f"Decided to call {', '.join(c['name'] for c in calls)}" if calls else "Replied without calling a tool"
        )
        thoughts = [t.strip() for t in (content.get("thinking"), content.get("text")) if t and t.strip()]
        card["reasoning"] = "\n\n".join(thoughts) or None
    elif step["kind"] == "tool":
        name = content.get("name", "")
        arguments = content.get("arguments") if isinstance(content.get("arguments"), dict) else {}
        result = content.get("result") if isinstance(content.get("result"), dict) else {}
        card["headline"] = _tool_headline(name, arguments, result)
        card["actor"] = "ai" if name == "propose_rule" else "code"
        if "error" not in result:
            card["evidence"] = _chips(_packets(result), arguments, result)
    elif step["kind"] == "evidence":
        items = content.get("items") or []
        card["actor"] = "code"
        card["headline"] = f"RAG Knowledge retrieved {_plural(len(items), 'passage')}"
        card["reasoning"] = ", ".join(str(i.get("id")) for i in items if isinstance(i, dict)) or None
    elif step["kind"] == "expectation":
        card["actor"] = "ai"
        clauses = [c for c in content.get("clauses") or [] if isinstance(c, str)]
        card["headline"] = (
            f"BAU split the requirement into {_plural(len(clauses), 'clause')} and stated what it expects to see"
            if clauses
            else "BAU stated what it expects to see"
        )
        checklist = "\n".join(f"C{i}: {c}" for i, c in enumerate(clauses, 1))
        card["reasoning"] = "\n\n".join(t for t in (checklist, content.get("text")) if t) or None
    elif step["kind"] == "component_error":
        label = COMPONENT_LABELS.get(content.get("component", ""), "A component")
        card["headline"] = f"{label} failed, so the round went on without it: {content.get('message', '')}"
    else:
        card["headline"] = f"The run stopped: {content.get('message', '')}"
    return card


_CONTROLLER_KINDS = ("model", "tool", "error", "evidence", "expectation", "component_error")


_BRIEF_COMPONENTS = ("monitoring", "rag", "bau")


def _split_steps(run: dict) -> tuple[list[dict], list[dict]]:
    """Splits the controller-role steps into the observer's brief and the controller's own steps (D87).

    The brief is what Monitoring, RAG Knowledge, and BAU write before a round's plan: each step of theirs that comes
    before the round's first model turn. The lane comes from the step itself, not its stored role, so runs recorded
    before D87 split the same way. Planning's own searches come after its first turn, so they stay with the controller.
    """
    brief: list[dict] = []
    own: list[dict] = []
    planning: set[int] = set()
    for s in run.get("steps") or []:
        if s.get("role", "controller") != "controller" or s["kind"] not in _CONTROLLER_KINDS:
            continue
        round_ = s.get("round", 1)
        if s["kind"] == "model":
            planning.add(round_)
        if round_ not in planning and step_component(s) in _BRIEF_COMPONENTS:
            brief.append(s)
        else:
            own.append(s)
    return brief, own


def _controller_steps(run: dict) -> list[dict]:
    """The steps of the controller's tool loop. The observer's brief, observations, and decisions are elsewhere."""
    return _split_steps(run)[1]


def narrate_brief(run: dict) -> dict[int, list[dict]]:
    """Narrates the observer's brief for each round: Monitoring's summary, RAG Knowledge's evidence, and BAU's
    expectation, in order (D87)."""
    rounds: dict[int, list[dict]] = {}
    for s in _split_steps(run)[0]:
        rounds.setdefault(s.get("round", 1), []).append(narrate_step(s))
    return rounds


def narrate_run(run: dict) -> list[dict]:
    """Narrates the steps of the controller's tool loop, in order."""
    return [narrate_step(s) for s in _controller_steps(run)]


# Observer and controller lanes

OUTCOME_LABELS = {"fail": "Rule says fail", "pass": "Rule says pass", "not_evaluated": "Rule says not evaluated"}
ASSESSMENT_LABELS = {"agree": "Agrees", "dispute": "Disputes", "unsupported": "Unsupported", "error": "Error"}
STANCE_LABELS = {"uphold": "Upholds", "challenge": "Challenges"}
ACTION_LABELS = {
    "accept": "Accept",
    "revise_rule": "Revise the rule",
    "rerun_observer": "Re-run the observer",
    "stop": "Stop",
}


def narrate_observation(obs: dict) -> dict:
    """Turns one observation into the labels that an observer card shows.

    The explanation and the critic's reason are the model's own words. `critic` and `revised` are None unless the
    observation has a critique or a revised first answer.
    """
    critique, initial = obs.get("critique"), obs.get("initial")
    return {
        "key": f"{obs['round']}-{obs['packet']}-{obs['rule_id']}",
        "packet": obs["packet"],
        "rule": f"{obs['rule_id']} v{obs['rule_version']}",
        "outcome_label": OUTCOME_LABELS.get(obs["outcome"], obs["outcome"]),
        "assessment": obs["assessment"],
        "assessment_label": ASSESSMENT_LABELS.get(obs["assessment"], obs["assessment"]),
        "explanation": obs.get("explanation") or "",
        "citations": list(obs.get("citations") or []),
        "critic": None
        if not critique
        else {
            "stance_label": STANCE_LABELS.get(critique["stance"], critique["stance"]),
            "reason": critique.get("reason") or "",
            "citations": list(critique.get("citations") or []),
        },
        "critic_error": obs.get("critique_error") or None,
        "revised": None
        if not initial
        else {
            "initial_label": ASSESSMENT_LABELS.get(initial.get("assessment"), str(initial.get("assessment"))),
            "initial_explanation": initial.get("explanation") or "",
        },
    }


def narrate_decision(d: dict) -> dict:
    """Turns a controller decision into a `StepTimeline` card. The reason is the model's own words."""
    label = ACTION_LABELS.get(d["action"], d["action"])
    return {
        "key": f"decision-{d['round']}",
        "kind": "model",
        "headline": f"Decision: {label}",
        "actor": "ai",
        "reasoning": d.get("reason") or None,
        "evidence": [],
        "raw": _raw(d),
    }


def narrate_controller(run: dict, component: str | None = None) -> list[dict]:
    """Narrates the controller lane: for each round a "Round N" header, its steps, and its decision.

    The decisions come from the run's steps, so a running run shows the rounds so far. A later round's header gives
    the reason it ran, from its `round` step. With a `component`, the lane keeps only that component's steps, and
    only the rounds that have any; the decisions belong to Planning.
    """
    steps = _controller_steps(run)
    decisions = [
        s["content"] for s in run.get("steps") or [] if s["kind"] == "decision" and isinstance(s.get("content"), dict)
    ] or list(run.get("decisions") or [])
    if component is not None:
        steps = [s for s in steps if step_component(s) == component]
        decisions = decisions if component == "planning" else []
    rounds = sorted({s.get("round", 1) for s in steps} | {d["round"] for d in decisions})
    reasons = {
        s.get("round", 1): s["content"]
        for s in run.get("steps") or []
        if s["kind"] == "round" and isinstance(s.get("content"), dict)
    }
    cards: list[dict] = []
    for number in rounds:
        cards.append(
            {
                "key": f"round-{number}",
                "kind": "tool",
                "headline": f"Round {number}",
                "actor": None,
                "reasoning": _round_reasoning(reasons.get(number)),
                "evidence": [],
                "raw": None,
            }
        )
        cards += [narrate_step(s) for s in steps if s.get("round", 1) == number]
        cards += [narrate_decision(d) for d in decisions if d["round"] == number]
    return cards


def _round_reasoning(reason: dict | None) -> str | None:
    """Says why a later round ran: the controller's decision and the disputes that triggered it."""
    if not reason:
        return None
    label = ACTION_LABELS.get(reason.get("action", ""), str(reason.get("action")))
    lines = [f"{label}: {reason.get('reason') or 'no reason recorded'}"]
    lines += [
        f"Packet {d.get('packet')}, rule {d.get('rule_id')} v{d.get('rule_version')}: {d.get('explanation', '')}"
        for d in reason.get("disputes") or []
        if isinstance(d, dict)
    ]
    return "\n".join(lines)


# Why chain


def _trial_for(run: dict, rule_id: str | None) -> dict | None:
    found = None
    for step in run.get("steps") or []:
        content = step.get("content") or {}
        is_trial = step.get("kind") == "tool" and content.get("name") == "trial_run"
        if is_trial and (content.get("arguments") or {}).get("rule_id") == rule_id:
            found = content.get("result")
    return found if isinstance(found, dict) and "error" not in found else None


def _approval_detail(rule: dict | None) -> str:
    status = (rule or {}).get("status")
    if status == "approved":
        return "You approved this rule, so it now decides verdicts."
    if status == "reviewed":
        return "Not approved yet. You reviewed this rule; approve it to count it in verdicts."
    return "Not approved yet. A draft rule decides nothing until you review and approve it."


def why_chain(finding: dict, run: dict, requirement: dict, proposed: list[dict]) -> list[dict]:
    """Explains one finding as six links: requirement, skill, rule, trial, packets, and approval."""
    rule_id, version = finding.get("rule_id"), finding.get("rule_version")
    rule = next((r for r in proposed if r.get("id") == rule_id and r.get("version") == version), None)
    rule = rule or next((r for r in proposed if r.get("id") == rule_id), None)
    trial = _trial_for(run, rule_id)
    packets = finding.get("packets") or []
    label = f"{rule_id} v{version}" if rule_id else "the rule"
    if trial:
        trial_detail = f"Code ran {label} over the capture and it failed on {trial.get('failed')} of {trial.get('checked')} packets."
    else:
        trial_detail = f"Code ran {label} over the capture. The trial result isn't in this run's steps."
    skill = f"{run.get('skill_name')} v{run.get('skill_version')}" if run.get("skill_name") else "the skill"
    return [
        {
            "stage": "requirement",
            "actor_label": ACTOR_LABELS["data"],
            "title": f"Requirement {requirement.get('id')}: {requirement.get('title')}",
            "detail": requirement.get("text") or "",
        },
        {
            "stage": "skill",
            "actor_label": ACTOR_LABELS["human"],
            "title": "A skill you approved briefed the agent",
            "detail": f"The agent worked from {skill}, which limits its tools and the rule kinds it may propose.",
        },
        {
            "stage": "rule",
            "actor_label": ACTOR_LABELS["ai"],
            "title": f"The agent proposed {label}" + (f": {rule['title']}" if rule and rule.get("title") else ""),
            "detail": finding.get("note") or "The agent gave no explanation.",
        },
        {
            "stage": "trial",
            "actor_label": ACTOR_LABELS["code"],
            "title": "Code tested the rule",
            "detail": trial_detail,
        },
        {
            "stage": "packets",
            "actor_label": ACTOR_LABELS["code"],
            "title": "The failing packets",
            "detail": "Packets: " + (", ".join(map(str, packets)) if packets else "none recorded") + ".",
        },
        {
            "stage": "approval",
            "actor_label": ACTOR_LABELS["human"],
            "title": "Your approval",
            "detail": _approval_detail(rule),
        },
    ]


# Score and compare explanations


def is_labeled(requirement: str | None) -> bool:
    """True for the one row that scores a labeled capture against its CSV's labels."""
    return requirement == LABELS_REQUIREMENT


def requirement_name(requirement: str) -> str:
    """Names a score row's requirement mid-sentence: its ID, or "all IPv6 checks" for a labeled capture."""
    return LABELS_TITLE[:1].lower() + LABELS_TITLE[1:] if is_labeled(requirement) else requirement


def _fault_nouns(labeled: bool) -> tuple[str, str]:
    """Returns the singular and plural of what a score counts: planted faults, or packets labeled noncompliant."""
    return ("noncompliant packet", "noncompliant packets") if labeled else ("planted fault", "planted faults")


def explain_score(row: dict | None, who: str, labeled: bool = False) -> dict[str, str]:
    """Explains a score row in one sentence each for recall, precision, and false alarms.

    `who` is "you", "the agent", or "the approved rules". With `labeled`, the row scores against a CSV's labels,
    so the sentences count noncompliant packets. Without ground truth, every sentence says so.
    """
    if row is None or row.get("planted") is None:
        return dict.fromkeys(("recall", "precision", "false_alarms"), NO_GROUND_TRUTH)
    one, many = _fault_nouns(labeled)
    subject = who[:1].upper() + who[1:]
    planted, detected, false_alarms = row["planted"], row["detected"], row["false_alarms"]
    flagged = detected + false_alarms
    if planted == 1:
        recall = f"{subject} {'found' if detected else 'missed'} the {one}."
    elif planted:
        recall = f"{subject} found {detected} of the {planted} {many}."
    elif labeled:
        recall = "No labeled packet is noncompliant, so recall isn't defined."
    else:
        recall = "No fault was planted for this requirement, so recall isn't defined."
    if flagged:
        precision = f"{detected} of {_plural(flagged, 'flag')} {subject.lower()} raised pointed at a {one}."
    else:
        precision = f"{subject} raised no flags, so precision isn't defined."
    alarms = (
        f"{subject} raised {_plural(false_alarms, 'false alarm')}, flags that match no {one}."
        if false_alarms
        else f"{subject} raised no false alarms."
    )
    said = {"recall": recall, "precision": precision, "false_alarms": alarms}
    unsure = row.get("inconclusive") or 0
    if unsure:
        said["inconclusive"] = (
            f"{subject} flagged {_plural(unsure, 'packet')} only in inconclusive findings: their citations"
            " didn't check out, or Planning didn't report their failing rule. They count toward no other score."
        )
    return said


def explain_passes(row: dict, labeled: bool = False) -> str | None:
    """Says how your passes count: a pass on a clean packet is correct, and one on a faulty packet is a miss.

    Returns None without ground truth or without the pass counts.
    """
    clean, faulty = row.get("passed_clean"), row.get("passed_faulty")
    if clean is None or faulty is None:
        return None
    good, bad = ("compliant", "noncompliant") if labeled else ("clean", "faulty")
    return (
        f"A pass on a {good} packet counts as correct, and one on a {bad} packet as a miss."
        f" You passed {_plural(clean, f'{good} packet')} and {_plural(faulty, f'{bad} packet')}."
    )


def percent(value: float | None) -> int | None:
    """Turns a ratio such as a recall of 0.5 into a whole percent, or None when it's unknown."""
    return None if value is None else round(value * 100)


def format_seconds(seconds: float | None) -> str:
    """Formats a duration as "2 min 20 s", "45 s", or "—" when unknown."""
    if seconds is None:
        return "—"
    total = round(seconds)
    minutes, rest = divmod(total, 60)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"


def _outcome(side: dict | None, name: str, first: bool, labeled: bool = False) -> str:
    """Describes one side. The first clause names the faults; the second refers back to them."""
    if side is None:
        return f"{name} hasn't run"
    timed = side.get("seconds") is not None
    planted, detected = side.get("planted"), side.get("detected")
    if planted is None:
        return f"{name} took {format_seconds(side['seconds'])}" if timed else f"{name} ran"
    time = f" ({format_seconds(side['seconds'])})" if timed else ""
    if planted == 0:
        alarms = side.get("false_alarms") or 0
        return f"{name} raised {_plural(alarms, 'false alarm')}{time}" if alarms else f"{name} raised no flags{time}"
    many = planted != 1
    one, plural = _fault_nouns(labeled)
    faults = f"the {planted} {plural}" if many else f"the {one}"
    refer = "them" if many else "it"
    if detected == planted and planted > 0:
        if timed and first:
            return f"{name} found {faults} in {format_seconds(side['seconds'])}"
        return f"{name} found {faults if first else refer}{time}"
    if detected:
        return f"{name} found {detected} of {faults}{time}"
    return f"{name} missed {faults if first else refer}{time}"


def compare_summary(row: dict, usecase: str | None = None) -> str:
    """Compares manual review with the AI agent for one requirement, in one sentence.

    A labeled row adds where its score comes from, and that it spans every IPv6 check; `usecase` names the
    guided check's requirement in that sentence.
    """
    labeled = is_labeled(row["requirement"])
    req = requirement_name(row["requirement"])
    ai, manual = row.get("ai"), row.get("manual")
    if ai is None and manual is None:
        return f"On {req}, neither the agent nor manual review has run."
    agent = _outcome(ai, "the agent", True, labeled)
    sentence = f"On {req}, {agent}; {_outcome(manual, 'manual review', ai is None, labeled)}."
    graded = [s for s in (ai, manual) if s is not None]
    if all(s.get("planted") is None for s in graded):
        sentence += " " + NO_GROUND_TRUTH
    elif labeled:
        sentence += " " + LABELS_NOTE + " " + labels_scope(usecase)
    elif all(s.get("planted") == 0 for s in graded):
        sentence += f" No fault was planted for {req}."
    return sentence


# Records that a rule couldn't check

_NOT_EVALUATED = re.compile(r"(\d+) not evaluated: (.+?) (?:is|are) missing")


def not_evaluated(count: int | None, detail: str | None) -> str | None:
    """Phrases a verdict's not-evaluated count as "3 not evaluated (missing hop limit)", or None for 0.

    `count` is the verdict's `not_evaluated`. The detail, such as "3 not evaluated: hop_limit is missing",
    adds only the field names; without them the phrase is "3 not evaluated". A `count` of None, from an agent
    step recorded before trial runs reported it, falls back to the count in the detail. A unit in a label,
    such as "(bytes)", drops, so the parentheses don't nest.
    """
    match = _NOT_EVALUATED.search(detail or "")
    if count is None:
        count = int(match.group(1)) if match else 0
    if not count:
        return None
    if match is None:
        return f"{count} not evaluated"
    labels = [re.sub(r" \([^)]*\)$", "", _inline(f.strip())) for f in match.group(2).split(",")]
    joined = labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]
    return f"{count} not evaluated (missing {joined})"


# Readable rules and packet columns

# The labels live in core, so the packet sections and the packet grid name fields alike.
_label = field_label


def _inline(field: str) -> str:
    """Returns a field's label for the middle of a sentence: lowercase, except acronyms such as PDU, ID, and ICMPv6."""
    return " ".join(w if sum(c.isupper() for c in w) > 1 else w.lower() for w in _label(field).split(" "))


# Shows each PDU type as its registry name and number; sorting and the number filter still use the number.
_PDU_TYPE_NAMES = {str(n): f"{t.name} ({n})" for n, t in PDU_TYPES.items()}

# Minimum widths for values that would otherwise be cut off when every field shows.
_WIDE = {"src": 150, "dst": 150, "ts_ns": 200, "timestamp": 130, "pdu_type": 170}
_OP_PHRASES = {"eq": "equal", "ne": "not equal", "lt": "be less than", "gt": "be greater than", "in": "be one of"}
_KIND_LABELS = {"field": "Field check", "cross_field": "Two-field check", "uniqueness": "Uniqueness check"}
_AUTHORS = {"seed": "Seed", "llm": "AI"}


def packet_columns(fields: list[str], show_all: bool, protocol: Protocol = "dis") -> list[dict]:
    """Builds AG Grid column definitions for the packet table.

    The columns are `fields` in order, then, when `show_all` is set, every other record field of `protocol`. Integer
    fields get a number filter. Every cell is monospace.
    """
    known = fields_for(protocol)
    names = [*fields, *(f for f in known if f not in fields)] if show_all else list(fields)
    columns = []
    for name in names:
        numeric = name in known and known[name].type == "int"
        column = {
            "field": name,
            "headerName": _label(name),
            "headerTooltip": known[name].description if name in known else None,
            "filter": "agNumberColumnFilter" if numeric else "agTextColumnFilter",
            "cellClass": "font-mono",
        }
        if name == "pdu_type":
            column["refData"] = _PDU_TYPE_NAMES
        if name == "index":
            column.update(maxWidth=90, minWidth=70)
        elif name in _WIDE:
            column["minWidth"] = _WIDE[name]
        columns.append({k: v for k, v in column.items() if v is not None})
    return columns


def _value(value: object) -> str:
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value)


def _applies_to(numbers: list[int] | None, protocol: str = "dis") -> str:
    if protocol == "ipv6":
        return "All packets"
    if not numbers:
        return "All PDUs"
    names = []
    for number in numbers:
        registered = pdu_type(number)
        names.append(registered.name if registered else f"type {number}")
    joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return f"{joined} PDUs"


# Rules on a yes-or-no derived field read better as their own sentence.
_FLAG_SENTENCES = {("src_is_multicast", 0): "Source address must not be multicast."}


def _sentence(kind: str, params: dict) -> str:
    if kind == "field" and params.get("op") == "eq" and (params.get("field"), params.get("value")) in _FLAG_SENTENCES:
        return _FLAG_SENTENCES[(params["field"], params["value"])]
    if kind == "field":
        label, op, value = _label(params["field"]), params["op"], params["value"]
        if op == "range":
            return f"{label} must be between {value[0]} and {value[1]}."
        return f"{label} must {_OP_PHRASES.get(op, op)} {_value(value)}."
    if kind == "cross_field":
        return f"{_label(params['left'])} must equal {_inline(params['right'])}."
    if kind == "uniqueness":
        keys = " / ".join(_inline(k) for k in params["key"])
        distinct = _inline(params["distinct"])
        limit = params.get("max_distinct", 1)
        if limit == 1:
            return f"Each {keys} has one {distinct}."
        return f"Each {keys} has at most {limit} {distinct} values."
    return f"A {kind} rule."


def describe_rule(rule: dict) -> dict:
    """Describes a rule in plain language, from fixed templates.

    Returns `{sentence, applies_to, kind_label, status, author, cites}`, for example the sentence "Declared length
    (bytes) must equal captured length (bytes)." and "All PDUs". An IPv6 rule applies to "All packets".
    """
    kind = rule.get("kind", "")
    status = rule.get("status", "")
    return {
        "sentence": _sentence(kind, rule.get("params") or {}),
        "applies_to": _applies_to(rule.get("applies_to"), rule.get("protocol") or "dis"),
        "kind_label": _KIND_LABELS.get(kind, kind),
        "status": status[:1].upper() + status[1:],
        "author": _AUTHORS.get(rule.get("author", ""), rule.get("author", "")),
        "cites": list(rule.get("cites") or []),
    }
