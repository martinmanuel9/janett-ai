"""The AI Enabler page's views: pure functions from an agent run to Dash components.

`janett_ai.ui.pages.ai` lays them out and wires the callbacks.
"""

from datetime import datetime

from dash import dcc, html

from janett_ai.core.agent.components import COMPONENT_LABELS
from janett_ai.core.agent.roles import MAX_ROUNDS
from janett_ai.ui import agent, narrate
from janett_ai.ui.citations import citation_chips
from janett_ai.ui.common import (
    BUTTON,
    BUTTON_PRIMARY,
    CARD,
    LABEL,
    SECTION_HINT,
    SECTION_TITLE,
    actor_badge,
    icon,
)
from janett_ai.ui.inspector import packet_chips
from janett_ui import ArchitectureCanvas, NumberTicker, StepTimeline

NO_RUN_YET = "No run yet. Choose a capture, a requirement, and a model, then select Run agent."
NO_FINDINGS = "The agent reported no findings."
NO_PROPOSALS = "The run finished without proposing a rule, so there's nothing to approve."
PICK_COMPONENT = "Select a component on the canvas to see what it does and show only its steps."
PICK_FINDING = "Select a finding to see why the agent reported it."
NO_OBSERVATIONS_YET = "No observations yet. Each appears as the observer reviews a packet."
NO_OBSERVATIONS = "The observer reviewed no packets in this run."
NO_ROUND_OBSERVATIONS = "The observer reviewed no packets in this round."
BRIEF_HEADING = "Before the plan"
REVIEW_HEADING = "Packet reviews"
WAITING = "Findings appear when the run finishes."
NOT_SCORED = "Scores appear when the run finishes."

_STATUS_DOT = {
    "running": "bg-violet-500 animate-pulse",
    "done": "bg-emerald-500",
    "failed": "bg-red-500",
    "stopped": "bg-amber-500",
}
ASSESSMENT_CLASSES = {
    "agree": "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
    "dispute": "border-amber-500/40 bg-amber-500/10 text-amber-800 dark:text-amber-300",
    "unsupported": "border-line bg-raised text-muted",
    "error": "border-red-500/40 bg-red-500/10 text-red-700 dark:text-red-300",
}
RULE_STATUS_CLASSES = {
    "draft": "border-line bg-raised text-muted",
    "reviewed": "border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300",
    "approved": "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
    "retired": "border-line bg-raised text-muted line-through",
}


# Pure views


def empty_note(text: str, name: str = "info") -> html.Div:
    return html.Div(
        [icon(name, "size-4 mt-0.5 text-muted"), html.P(text, className="text-sm text-muted")],
        className="flex items-start gap-2 rounded-lg border border-dashed border-line px-4 py-3",
    )


def _section(title: str, hint: str | None, body, ident: str | None = None, extra=None) -> html.Section:
    head = [html.H2(title, className=SECTION_TITLE)]
    if hint:
        head.append(html.P(hint, className=SECTION_HINT))
    header = html.Div(
        [html.Div(head, className="flex flex-col gap-0.5"), *([extra] if extra else [])],
        className="flex items-start justify-between gap-3",
    )
    inner = html.Div(body, id=ident, className="mt-4") if ident else html.Div(body, className="mt-4")
    return html.Section([header, inner], className=f"{CARD} p-5")


def status_pill(run: dict | None, stopping: bool = False, now: datetime | None = None) -> html.Div:
    """Shows the run's status as a pill: a colored dot and the status line."""
    if run is None:
        return html.Div()
    dot = _STATUS_DOT.get(run["status"], "bg-zinc-500")
    return html.Div(
        [
            html.Span(className=f"size-2 rounded-full {dot}"),
            html.Span(f"Run {run['id']}", className="font-medium text-fg"),
            html.Span("·", className="text-muted"),
            html.Span(agent.status_line(run, now, stopping=stopping), className="text-muted"),
        ],
        className="inline-flex max-w-full items-center gap-2 rounded-full border border-line bg-raised/60 px-3 py-1"
        " text-xs",
    )


def _round_line(run: dict) -> str | None:
    """Says which round the run is in, and why a later round ran: "Round 2 of up to 3: BAU disputed packet 7."."""
    steps = run.get("steps") or []
    if not steps:
        return None
    number = max(s.get("round", 1) for s in steps)
    line = f"Round {number} of up to {run.get('rounds') or MAX_ROUNDS}"
    reason = next(
        (
            s["content"]
            for s in steps
            if s["kind"] == "round" and s.get("round") == number and isinstance(s.get("content"), dict)
        ),
        None,
    )
    packets = sorted({d.get("packet") for d in (reason or {}).get("disputes") or [] if isinstance(d, dict)} - {None})
    if packets:
        listed = ", ".join(str(p) for p in packets)
        return f"{line}: BAU disputed {'packet' if len(packets) == 1 else 'packets'} {listed}."
    return f"{line}."


def _canvas_note(run: dict | None, active: str | None) -> html.Div:
    if run is None:
        text, tone = "Start a run to watch it move through the AI Enabler.", "text-muted"
    elif run["status"] == "running":
        where = f" The run is in {COMPONENT_LABELS[active]}." if active else ""
        text, tone = (
            f"{_round_line(run) or 'Starting.'}{where} Each step appears in the lanes as it happens.",
            "text-muted",
        )
    elif run["status"] in ("failed", "stopped"):
        text, tone = (
            f"The run {run['status']}: {run.get('error') or 'no details'}",
            "text-red-600 dark:text-red-400",
        )
    elif not run.get("proposed"):
        text, tone = NO_PROPOSALS, "text-muted"
    elif any(r.get("status") == "approved" for r in run["proposed"]):
        text, tone = "You approved a proposed rule, so code can now run it and decide verdicts.", "text-muted"
    else:
        text, tone = (
            "Your turn: review and approve the proposed rules. Until then they decide nothing.",
            "text-amber-700 dark:text-amber-300",
        )
    return html.P(text, className=f"text-sm {tone}")


def component_card(component: str | None) -> html.Div:
    """Explains one AI Enabler component: who acts, what it does, its input, and its output."""
    detail = narrate.COMPONENT_DETAILS.get(component or "")
    if detail is None:
        return html.P(PICK_COMPONENT, className="text-sm text-muted")
    column = "flex flex-col gap-1"
    return html.Div(
        [
            html.Div(
                [
                    html.H3(detail["title"], className="text-sm font-semibold text-fg"),
                    actor_badge(detail["actor_label"]),
                ],
                className="flex items-center gap-2",
            ),
            html.Div(
                [
                    html.Div(
                        [
                            html.Span("What it does", className=LABEL),
                            html.P(detail["what"], className="text-sm text-fg"),
                        ],
                        className=column,
                    ),
                    html.Div(
                        [html.Span("Input", className=LABEL), html.P(detail["inputs"], className="text-sm text-fg")],
                        className=column,
                    ),
                    html.Div(
                        [html.Span("Output", className=LABEL), html.P(detail["outputs"], className="text-sm text-fg")],
                        className=column,
                    ),
                ],
                className="mt-3 grid gap-3",
            ),
        ],
        className="component-card rounded-lg border border-line bg-raised/40 p-4",
    )


def _timeline_note(run: dict | None, steps: list[dict], component: str | None) -> html.Div | None:
    """Says what the timeline shows: nothing yet, or only the selected component's steps."""
    if component in COMPONENT_LABELS and run is not None:
        label = COMPONENT_LABELS[component]
        if not steps:
            where = " Its brief is in the Observer lane." if component in ("monitoring", "rag", "bau") else ""
            return empty_note(
                f"The controller lane has no {label} steps.{where} Select {label} again to show every step."
            )
        if component in ("monitoring", "rag", "bau"):
            return empty_note(
                f"Showing only Planning's own {label} steps. Its brief is in the Observer lane."
                f" Select {label} again to show every step."
            )
        return empty_note(f"Showing only the {label} steps. Select {label} again to show every step.")
    if steps:
        return None
    return empty_note(NO_RUN_YET if run is None else "Waiting for the first step…")


def _finding_label(finding: dict) -> str:
    return f"{finding['rule_id']} v{finding['rule_version']}" if finding.get("rule_id") else finding["requirement"]


def disputed_packets(finding: dict, observations: list[dict]) -> int:
    """Counts the packets of `finding` that the observer disputes with at least one verified citation.

    Each packet counts once, by its final observation of the finding's rule version, which is the one from the latest round.
    """
    final: dict[int, dict] = {}
    for obs in sorted(observations, key=lambda o: o["round"]):
        same_rule = (obs["rule_id"], obs["rule_version"]) == (finding.get("rule_id"), finding.get("rule_version"))
        if same_rule and obs["packet"] in (finding.get("packets") or []):
            final[obs["packet"]] = obs
    return sum(
        1
        for obs in final.values()
        if obs["assessment"] == "dispute" and any(c.get("status") == "verified" for c in obs.get("citations") or [])
    )


def _badge(text: str, classes: str) -> html.Span:
    return html.Span(text, className=f"rounded-md border px-1.5 py-0.5 text-xs font-medium {classes}")


def findings_view(run: dict | None, selected: int) -> html.Div:
    """Lists the findings as selectable cards. A running run shows a waiting note."""
    if run is None or run["status"] == "running":
        return empty_note(WAITING)
    findings = run.get("findings") or []
    if not findings:
        return empty_note(NO_FINDINGS, "check")
    cards = []
    for index, finding in enumerate(findings):
        packets = finding.get("packets") or []
        chosen = index == selected
        disputed = disputed_packets(finding, (run or {}).get("observations") or [])
        unsure = finding.get("status") == "inconclusive"
        cards.append(
            html.Button(
                [
                    html.Div(
                        [
                            html.Span(_finding_label(finding), className="font-mono text-xs font-medium text-fg"),
                            html.Span(
                                f"{len(packets)} {'packet' if len(packets) == 1 else 'packets'}",
                                className="rounded-md bg-red-500/10 px-1.5 py-0.5 text-xs font-medium text-red-700"
                                " dark:text-red-300",
                            ),
                        ],
                        className="flex items-center justify-between gap-2",
                    ),
                    html.P(
                        finding.get("note") or "No explanation.", className="mt-1.5 line-clamp-2 text-sm text-muted"
                    ),
                    *(
                        [
                            html.Div(
                                [
                                    *([_badge("Inconclusive", ASSESSMENT_CLASSES["dispute"])] if unsure else []),
                                    *(
                                        [
                                            _badge(
                                                f"Disputed on {disputed} {'packet' if disputed == 1 else 'packets'}",
                                                ASSESSMENT_CLASSES["dispute"],
                                            )
                                        ]
                                        if disputed
                                        else []
                                    ),
                                ],
                                className="mt-2 flex flex-wrap gap-1.5",
                            )
                        ]
                        if unsure or disputed
                        else []
                    ),
                    *(
                        [html.P(finding["reason"], className="mt-1.5 text-xs text-muted")]
                        if unsure and finding.get("reason")
                        else []
                    ),
                ],
                id={"type": "ai-finding", "index": index},
                n_clicks=0,
                className="w-full rounded-lg border px-3.5 py-3 text-left transition-colors "
                + (
                    "border-violet-500 bg-violet-500/5 ring-1 ring-violet-500/40"
                    if chosen
                    else "border-line bg-surface hover:border-zinc-400 dark:hover:border-zinc-600"
                ),
                **{"aria-pressed": "true" if chosen else "false"},
            )
        )
    return html.Div(cards, className="flex flex-col gap-2")


def why_view(chain: list[dict], extras: dict | None = None) -> html.Ol:
    """Draws the why chain as six linked cards, top to bottom. `extras` adds a component under a stage's detail."""
    extras = extras or {}
    items = []
    for number, link in enumerate(chain, start=1):
        last = number == len(chain)
        rail = html.Div(
            [
                html.Span(
                    str(number),
                    className="flex size-6 items-center justify-center rounded-full border border-violet-500/50"
                    " bg-violet-500/10 text-xs font-semibold text-violet-700 dark:text-violet-300",
                ),
                *([] if last else [html.Span(className="w-px flex-1 bg-gradient-to-b from-violet-500/40 to-line")]),
            ],
            className="flex flex-col items-center gap-1",
        )
        card = html.Div(
            [
                html.Div(
                    [html.H3(link["title"], className="text-sm font-medium text-fg"), actor_badge(link["actor_label"])],
                    className="flex flex-wrap items-start justify-between gap-2",
                ),
                html.P(link["detail"], className="mt-1 text-sm text-muted"),
                *([html.Div(extras[link["stage"]], className="mt-2")] if link["stage"] in extras else []),
            ],
            className=f"why-card why-{link['stage']} mb-3 flex-1 rounded-lg border border-line bg-raised/40 px-3.5 py-3",
        )
        items.append(html.Li([rail, card], className="flex gap-3"))
    return html.Ol(items, className="flex flex-col")


def why_panel(run: dict | None, requirements: list[dict], selected: int) -> html.Div:
    findings = (run or {}).get("findings") or []
    if run is None or run["status"] == "running" or not findings:
        return empty_note(PICK_FINDING)
    finding = findings[selected]
    requirement = next(
        (r for r in requirements if r.get("id") == finding["requirement"]), {"id": finding["requirement"]}
    )
    chain = narrate.why_chain(finding, run, requirement, run.get("proposed") or [])
    packets = finding.get("packets") or []
    extras = {"packets": packet_chips("ai", run["capture_id"], packets)} if packets and "capture_id" in run else {}
    rule = next(
        (
            r
            for r in run.get("proposed") or []
            if (r["id"], r["version"]) == (finding.get("rule_id"), finding.get("rule_version"))
        ),
        None,
    )
    if rule and rule.get("resolved_citations"):
        extras["rule"] = citation_chips("ai-cite", rule["resolved_citations"], f"why-{rule['id']}-{rule['version']}")
    return why_view(chain, extras)


def _rule_button(label: str, action: str, rule: dict, enabled: bool, primary: bool) -> html.Button:
    ident = {"type": "agent-rule-action", "action": action, "rule": rule["id"], "version": rule["version"]}
    return html.Button(
        label, id=ident, n_clicks=0, disabled=not enabled, className=BUTTON_PRIMARY if primary else BUTTON
    )


def proposed_view(run: dict | None) -> html.Div:
    """Lists the rules the run proposed, each with Review and Approve."""
    proposed = (run or {}).get("proposed") or []
    if not proposed:
        return empty_note(
            "The agent hasn't proposed a rule yet." if run and run["status"] == "running" else "No proposed rules."
        )
    cards = []
    for rule in proposed:
        status = rule["status"]
        cards.append(
            html.Div(
                [
                    html.Div(
                        [
                            html.Div(
                                [
                                    html.Span(
                                        f"{rule['id']} v{rule['version']}",
                                        className="font-mono text-xs font-medium text-fg",
                                    ),
                                    html.Span(
                                        status.capitalize(),
                                        className="rounded-full border px-2 py-0.5 text-xs font-medium "
                                        + RULE_STATUS_CLASSES.get(status, RULE_STATUS_CLASSES["draft"]),
                                    ),
                                ],
                                className="flex items-center gap-2",
                            ),
                            html.P(
                                [
                                    rule.get("title") or "Untitled rule",
                                    html.Span(f" · {rule['kind']}", className="text-muted"),
                                ],
                                className="mt-1 text-sm text-fg",
                            ),
                            *(
                                [
                                    html.Div(
                                        citation_chips(
                                            "ai-cite",
                                            rule["resolved_citations"],
                                            f"proposed-{rule['id']}-{rule['version']}",
                                        ),
                                        className="mt-2",
                                    )
                                ]
                                if rule.get("resolved_citations")
                                else []
                            ),
                        ],
                        className="min-w-0",
                    ),
                    html.Div(
                        [
                            _rule_button("Review", "review", rule, status == "draft", status == "draft"),
                            _rule_button("Approve", "approve", rule, status == "reviewed", status == "reviewed"),
                        ],
                        className="flex shrink-0 gap-2",
                    ),
                ],
                className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line px-3.5 py-3",
            )
        )
    return html.Div(cards, className="flex flex-col gap-2")


def rule_buttons(view, action: str) -> list[html.Button]:
    """Finds the rule buttons for `action` in a proposed-rules view."""
    found = []
    ident = getattr(view, "id", None)
    if isinstance(ident, dict) and ident.get("type") == "agent-rule-action" and ident.get("action") == action:
        found.append(view)
    children = getattr(view, "children", None)
    for child in children if isinstance(children, list | tuple) else [children]:
        if hasattr(child, "to_plotly_json"):
            found += rule_buttons(child, action)
    return found


def _tile(label: str, value, suffix: str, sentence: str) -> html.Div:
    return html.Div(
        [
            html.Span(label, className="text-xs font-medium text-muted"),
            NumberTicker(value=value, suffix=suffix, className="mt-1 text-3xl font-semibold tracking-tight text-fg"),
            html.P(sentence, className="mt-2 text-xs leading-relaxed text-muted"),
        ],
        className="flex flex-col rounded-lg border border-line bg-raised/40 p-4",
    )


def score_blocks(rows: list[dict], who: str, usecase: str | None = None) -> html.Div:
    """Shows recall, precision, and false alarms per requirement, each with a sentence from `explain_score`.

    `who` is "you", "the agent", or "the approved rules". A labeled row says that its labels span every IPv6
    check; `usecase`, the requirement of the check, names it in that sentence.
    """
    blocks = []
    for row in rows:
        labeled = narrate.is_labeled(row["requirement"])
        said = narrate.explain_score(row, who, labeled)
        against = (
            f"Against the CSV's labels, for {narrate.requirement_name(row['requirement'])}"
            if labeled
            else f"Against the planted faults for {row['requirement']}"
        )
        blocks.append(
            html.Div(
                [
                    html.Div(against, className="mb-2 text-xs text-muted"),
                    *(
                        [html.P(narrate.labels_scope(usecase), className="labels-scope mb-2 text-xs text-fg")]
                        if labeled
                        else []
                    ),
                    html.Div(
                        [
                            _tile("Recall", narrate.percent(row.get("recall")), " %", said["recall"]),
                            _tile("Precision", narrate.percent(row.get("precision")), " %", said["precision"]),
                            _tile("False alarms", row["false_alarms"], "", said["false_alarms"]),
                            # Only the agent's findings can be inconclusive.
                            *(
                                [
                                    _tile(
                                        "Inconclusive",
                                        row.get("inconclusive") or 0,
                                        "",
                                        said.get("inconclusive") or "No finding was inconclusive.",
                                    )
                                ]
                                if who == "the agent"
                                else []
                            ),
                        ],
                        className="grid gap-3 sm:grid-cols-2 "
                        + ("xl:grid-cols-4" if who == "the agent" else "sm:grid-cols-3"),
                    ),
                    *(
                        [
                            html.Div(
                                [
                                    _tile(
                                        "Passes on clean packets",
                                        row["passed_clean"],
                                        "",
                                        "Packets you passed that hold no planted fault. These are correct.",
                                    ),
                                    _tile(
                                        "Passes on faulty packets",
                                        row["passed_faulty"],
                                        "",
                                        "Packets you passed that hold a planted fault. These are misses.",
                                    ),
                                ],
                                className="manual-passes mt-3 grid gap-3 sm:grid-cols-2",
                            )
                        ]
                        if who == "you" and "passed_clean" in row
                        else []
                    ),
                ]
            )
        )
    return html.Div(blocks, className="flex flex-col gap-4")


def scores_view(run: dict | None) -> html.Div:
    """Shows recall, precision, and false alarms for a finished run, each with a plain sentence."""
    if run is None or run["status"] == "running":
        return empty_note(NOT_SCORED)
    if run["status"] != "done":
        return empty_note(f"The run {run['status']}, so there is no score.")
    rows = run.get("score")
    if not rows:
        return empty_note(narrate.NO_GROUND_TRUTH)
    return score_blocks(rows, "the agent", run.get("requirement_id"))


def _words(label: str, text: str) -> html.Div:
    """Shows text that a model wrote, under a label that says so."""
    return html.Div(
        [html.Span(label, className="text-xs font-medium text-muted"), html.P(text, className="text-sm text-fg")],
        className="flex flex-col gap-0.5",
    )


CRITIC_UNAVAILABLE = "Policy check unavailable"


def _observer_card(obs: dict, capture_id: int) -> html.Div:
    card = narrate.narrate_observation(obs)
    owner = f"obs-{card['key']}"
    nested = "rounded-md border border-line bg-surface px-3 py-2"
    critic, revised = card["critic"], card["revised"]
    return html.Div(
        [
            html.Div(
                [
                    packet_chips("ai", capture_id, [card["packet"]], owner),
                    html.Span(card["rule"], className="font-mono text-xs text-muted"),
                    html.Span(f"Round {obs['round']}", className="text-xs text-muted"),
                    html.Span(card["outcome_label"], className="text-xs text-fg"),
                    _badge(card["assessment_label"], ASSESSMENT_CLASSES.get(card["assessment"], "border-line")),
                ],
                className="flex flex-wrap items-center gap-2",
            ),
            _words("Observer's words", card["explanation"]),
            *([html.Div(citation_chips("ai-cite", card["citations"], owner))] if card["citations"] else []),
            *(
                [
                    html.Div(
                        [
                            html.Span("Revised answer", className="text-xs font-semibold text-fg"),
                            html.P(
                                f"The observer first answered {revised['initial_label']}, then changed its answer.",
                                className="text-sm text-muted",
                            ),
                            *(
                                [_words("First answer, in the model's words", revised["initial_explanation"])]
                                if revised["initial_explanation"]
                                else []
                            ),
                        ],
                        className=f"{nested} flex flex-col gap-1",
                    )
                ]
                if revised
                else []
            ),
            *(
                [
                    html.Div(
                        [
                            html.Div(
                                [
                                    html.Span("Policy check", className="text-xs font-semibold text-fg"),
                                    html.Span(critic["stance_label"], className="text-xs text-muted"),
                                ],
                                className="flex items-center gap-2",
                            ),
                            _words("Policy check's words", critic["reason"]),
                            *(
                                [html.Div(citation_chips("ai-cite", critic["citations"], f"critic-{card['key']}"))]
                                if critic["citations"]
                                else []
                            ),
                        ],
                        className=f"{nested} flex flex-col gap-1.5",
                    )
                ]
                if critic
                else []
            ),
            *(
                [
                    html.Div(
                        [
                            html.Span(CRITIC_UNAVAILABLE, className="text-xs font-semibold text-fg"),
                            html.P(card["critic_error"], className="text-sm text-muted"),
                        ],
                        className="critic-unavailable flex flex-col gap-1 rounded-md border border-amber-500/40"
                        " bg-amber-500/10 px-3 py-2",
                    )
                ]
                if card["critic_error"]
                else []
            ),
        ],
        className="observer-card flex flex-col gap-2 rounded-lg border border-line bg-raised/40 px-3.5 py-3",
    )


def observer_lane(run: dict | None, capture_id: int) -> html.Div:
    """Shows the observer's work round by round (D87): the brief that Monitoring, RAG Knowledge, and BAU write before
    the plan, then one card for each packet the observer reviewed after Execution."""
    observations = (run or {}).get("observations") or []
    brief = narrate.narrate_brief(run) if run else {}
    if not observations and not brief:
        done = run is not None and run["status"] != "running"
        return empty_note(NO_OBSERVATIONS if done else NO_OBSERVATIONS_YET)
    done = run is not None and run["status"] != "running"
    rounds = sorted(set(brief) | {o.get("round", 1) for o in observations})
    parts: list = []
    for number in rounds:
        reviewed = [o for o in observations if o.get("round", 1) == number]
        parts.append(html.H3(f"Round {number}", className="text-sm font-semibold text-fg"))
        if brief.get(number):
            parts.append(html.Span(BRIEF_HEADING, className="text-xs font-semibold text-muted"))
            cards = [{**c, "key": f"{run['id']}:brief:{c['key']}"} for c in brief[number]]
            parts.append(StepTimeline(steps=cards, open_keys=[], className="observer-brief"))
        parts.append(html.Span(REVIEW_HEADING, className="text-xs font-semibold text-muted"))
        if reviewed:
            parts += [_observer_card(o, capture_id) for o in reviewed]
        else:
            last = number == rounds[-1]
            parts.append(empty_note(NO_OBSERVATIONS_YET if last and not done else NO_ROUND_OBSERVATIONS))
    return html.Div(parts, className="flex max-h-[48rem] flex-col gap-2 overflow-y-auto")


def controller_lane(run: dict | None, component: str | None = None) -> list[dict]:
    """Returns the controller lane's cards for `StepTimeline`: each round's header, steps, and decision.

    With a `component`, it returns only that component's steps.
    """
    return narrate.narrate_controller(run, component) if run else []


def run_state(
    run: dict | None,
    requirements: list[dict],
    selected: int = 0,
    stopping: int | None = None,
    now: datetime | None = None,
    component: str | None = None,
) -> dict:
    """Computes everything the page shows for `run`, keyed by what it updates.

    `selected` is the index of the chosen finding; it is clamped to the findings. `stopping` is the ID of the run
    that **Stop** asked to stop. `component` is the component selected on the canvas; the timeline shows only its
    steps.
    """
    findings = (run or {}).get("findings") or []
    selected = min(max(selected or 0, 0), max(len(findings) - 1, 0))
    canvas = narrate.canvas_state((run or {}).get("steps") or [], (run or {}).get("status"))
    steps = [{**s, "key": f"{run['id']}:{s['key']}"} for s in controller_lane(run, component)]
    return {
        "steps": steps,
        "observer": observer_lane(run, (run or {}).get("capture_id", 0)),
        "timeline_empty": _timeline_note(run, steps, component),
        **canvas,
        "running": bool(run) and run["status"] == "running",
        "status": status_pill(run, stopping=bool(run) and stopping == run["id"], now=now),
        "canvas_note": _canvas_note(run, canvas["active"]),
        "findings": findings_view(run, selected),
        "why": why_panel(run, requirements, selected),
        "proposed": proposed_view(run),
        "scores": scores_view(run),
    }


OBSERVER_DESCRIPTION = (
    "Monitoring, RAG Knowledge, and BAU. Before each round's plan, it summarizes the capture, retrieves passages,"
    " and states what it expects. After Execution, it reviews packets against the rules' verdicts."
)
CONTROLLER_DESCRIPTION = (
    "Planning, Policies, and Execution. It proposes rules, trial-runs them, and decides after each round."
)


def run_view(state: dict) -> html.Div:
    """Lays out the canvas, the timeline, and the findings column for a `run_state`."""
    canvas = _section(
        "Where the run is",
        "The AI Enabler, as the architecture draws it. Select a component to show only its steps.",
        [
            ArchitectureCanvas(
                id="ai-canvas",
                active=state["active"],
                previous=state["previous"],
                done=state["done"],
                failed=state["failed"],
                counts=state["counts"],
                selected=None,
            ),
            html.Div(state["canvas_note"], id="ai-canvas-note", className="mt-3"),
        ],
    )
    timeline = _section(
        "Controller",
        CONTROLLER_DESCRIPTION + " Each card is one step, in order."
        " Headlines come from fixed templates; the model's own words are labeled.",
        [
            html.Div(component_card(None), id="ai-component", className="mb-3"),
            html.Div(state["timeline_empty"], id="ai-timeline-empty"),
            StepTimeline(id="ai-timeline", steps=state["steps"], open_keys=[]),
        ],
    )
    observer = _section(
        "Observer",
        OBSERVER_DESCRIPTION + " It never changes a verdict, a finding, or a score.",
        state["observer"],
        "ai-observer",
    )
    side = html.Div(
        [
            _section("Findings", "What the agent reported. Select one to see why.", state["findings"], "ai-findings"),
            _section(
                "Why this finding",
                "The chain from requirement to approval, and who acted at each link.",
                state["why"],
                "ai-why",
            ),
            _section(
                "Proposed rules",
                "A draft decides nothing until you review and approve it.",
                state["proposed"],
                "agent-proposed",
            ),
            _section("Score", "How the agent did against the planted faults.", state["scores"], "ai-scores"),
        ],
        className="flex min-w-0 flex-col gap-6",
    )
    return html.Div(
        [
            canvas,
            html.Div(
                [html.Div([observer, timeline], className="flex min-w-0 flex-col gap-6"), side],
                className="grid items-start gap-6 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]",
            ),
        ],
        className="flex flex-col gap-6",
    )


def history_options(runs: list[dict]) -> list[dict]:
    return [
        {"label": f"Run {r['id']} · {r['requirement_id']} · {r['status']} · {r['created']}", "value": r["id"]}
        for r in runs
    ]


def missing_run(run_id: str) -> html.Div:
    return html.Div(
        [
            html.Div(
                icon("info", "size-5"),
                className="flex size-10 items-center justify-center rounded-full bg-raised text-muted",
            ),
            html.H1(f"No run {run_id}", className="mt-4 text-lg font-semibold text-fg"),
            html.P("The run doesn't exist, or the API removed it.", className="mt-1 text-sm text-muted"),
            dcc.Link(
                [html.Span("Go to AI Enabler"), icon("arrow", "size-4")],
                href="/ai",
                className="mt-5 inline-flex items-center gap-1.5 rounded-lg bg-violet-600 px-3 py-1.5 text-sm font-medium"
                " text-white hover:bg-violet-500",
            ),
        ],
        className=f"{CARD} mx-auto mt-12 flex max-w-md flex-col items-center px-8 py-10 text-center",
    )
