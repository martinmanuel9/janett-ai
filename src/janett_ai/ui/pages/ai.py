"""The AI analysis page: run the agent on one use case and follow every step in plain language.

The layout builds every component once, with a stable ID. While a run is running, the poll callback updates only
their props, so the timeline never remounts and an open **Show raw** expander stays open.
"""

from datetime import datetime

from dash import ALL, Input, Output, State, ctx, dcc, html, no_update

from janett_ai.ui import agent, narrate
from janett_ai.ui.client import ApiClient, ApiError
from janett_ai.ui.common import (
    BUTTON,
    CARD,
    LABEL,
    SECTION_HINT,
    SECTION_TITLE,
    _clicked,
    _guarded,
    actor_badge,
    error_alert,
    icon,
)
from janett_ui import BorderBeam, NumberTicker, ShimmerButton, StepTimeline, WorkflowCanvas

NO_RUN_YET = "No run yet. Choose a capture, a use case, and a model, then select Run agent."
NO_FINDINGS = "The agent reported no findings."
NO_PROPOSALS = "The run finished without proposing a rule, so there's nothing to approve."
PICK_STAGE = "Select a stage on the canvas to see what happens there and who does it."
PICK_FINDING = "Select a finding to see why the agent reported it."
WAITING = "Findings appear when the run finishes."
NOT_SCORED = "Scores appear when the run finishes."

_STATUS_DOT = {
    "running": "bg-violet-500 animate-pulse",
    "done": "bg-emerald-500",
    "failed": "bg-red-500",
    "stopped": "bg-amber-500",
}
_RULE_STATUS = {
    "draft": "border-line bg-raised text-muted",
    "reviewed": "border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300",
    "approved": "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
    "retired": "border-line bg-raised text-muted line-through",
}
_DROPDOWN = "jn-dropdown"


# Pure views


def _empty(text: str, name: str = "info") -> html.Div:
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


def _canvas_note(run: dict | None, active: str | None) -> html.Div:
    if run is None:
        text, tone = "Start a run to move the check along the workflow.", "text-muted"
    elif run["status"] == "running":
        text, tone = "The agent is working. Each step appears in the timeline as it happens.", "text-muted"
    elif run["status"] in ("failed", "stopped"):
        text, tone = (
            f"The run {run['status']} at the agent stage: {run.get('error') or 'no details'}",
            "text-red-600 dark:text-red-400",
        )
    elif active is None:
        text, tone = NO_PROPOSALS + " Every stage the run reached is done.", "text-muted"
    elif active == "approval":
        text, tone = (
            "Your turn: review and approve the proposed rules. Until then they decide nothing.",
            "text-amber-700 dark:text-amber-300",
        )
    else:
        text, tone = "You approved a proposed rule, so code can now run it and decide verdicts.", "text-muted"
    return html.P(text, className=f"text-sm {tone}")


def stage_card(node_id: str | None) -> html.Div:
    """Explains one workflow stage: what happens, its input, its output, and who acts."""
    detail = narrate.STAGE_DETAILS.get(node_id or "")
    if detail is None:
        return _empty(PICK_STAGE)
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
                            html.Span("What happens", className=LABEL),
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
                className="mt-3 grid gap-4 sm:grid-cols-3",
            ),
        ],
        className="rounded-lg border border-line bg-raised/40 p-4",
    )


def _finding_label(finding: dict) -> str:
    return f"{finding['rule_id']} v{finding['rule_version']}" if finding.get("rule_id") else finding["requirement"]


def findings_view(run: dict | None, selected: int) -> html.Div:
    """Lists the findings as selectable cards. A running run shows a waiting note."""
    if run is None or run["status"] == "running":
        return _empty(WAITING)
    findings = run.get("findings") or []
    if not findings:
        return _empty(NO_FINDINGS, "check")
    cards = []
    for index, finding in enumerate(findings):
        packets = finding.get("packets") or []
        chosen = index == selected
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


def why_view(chain: list[dict]) -> html.Ol:
    """Draws the why chain as six linked cards, top to bottom."""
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
            ],
            className=f"why-card why-{link['stage']} mb-3 flex-1 rounded-lg border border-line bg-raised/40 px-3.5 py-3",
        )
        items.append(html.Li([rail, card], className="flex gap-3"))
    return html.Ol(items, className="flex flex-col")


def why_panel(run: dict | None, requirements: list[dict], selected: int) -> html.Div:
    findings = (run or {}).get("findings") or []
    if run is None or run["status"] == "running" or not findings:
        return _empty(PICK_FINDING)
    finding = findings[selected]
    requirement = next(
        (r for r in requirements if r.get("id") == finding["requirement"]), {"id": finding["requirement"]}
    )
    return why_view(narrate.why_chain(finding, run, requirement, run.get("proposed") or []))


def _rule_button(label: str, action: str, rule: dict, enabled: bool, primary: bool) -> html.Button:
    ident = {"type": "agent-rule-action", "action": action, "rule": rule["id"], "version": rule["version"]}
    style = (
        BUTTON
        if not primary
        else BUTTON.replace("bg-surface px-3", "bg-violet-600 px-3 text-white border-violet-600 hover:bg-violet-500")
    )
    return html.Button(label, id=ident, n_clicks=0, disabled=not enabled, className=style)


def proposed_view(run: dict | None) -> html.Div:
    """Lists the rules the run proposed, each with Review and Approve."""
    proposed = (run or {}).get("proposed") or []
    if not proposed:
        return _empty(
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
                                        status,
                                        className="rounded-full border px-2 py-0.5 text-xs font-medium "
                                        + _RULE_STATUS.get(status, _RULE_STATUS["draft"]),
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


def _percent(value: float | None) -> float | None:
    return None if value is None else round(value * 100)


def _tile(label: str, value, suffix: str, sentence: str) -> html.Div:
    return html.Div(
        [
            html.Span(label, className="text-xs font-medium text-muted"),
            NumberTicker(value=value, suffix=suffix, className="mt-1 text-3xl font-semibold tracking-tight text-fg"),
            html.P(sentence, className="mt-2 text-xs leading-relaxed text-muted"),
        ],
        className="flex flex-col rounded-lg border border-line bg-raised/40 p-4",
    )


def scores_view(run: dict | None) -> html.Div:
    """Shows recall, precision, and false alarms for a finished run, each with a plain sentence."""
    if run is None or run["status"] == "running":
        return _empty(NOT_SCORED)
    if run["status"] != "done":
        return _empty(f"The run {run['status']}, so there is no score.")
    rows = run.get("score")
    if not rows:
        return _empty(narrate.NO_GROUND_TRUTH)
    blocks = []
    for row in rows:
        said = narrate.explain_score(row, "the agent")
        blocks.append(
            html.Div(
                [
                    html.Div(
                        f"Against the planted faults for {row['requirement']}", className="mb-2 text-xs text-muted"
                    ),
                    html.Div(
                        [
                            _tile("Recall", _percent(row.get("recall")), " %", said["recall"]),
                            _tile("Precision", _percent(row.get("precision")), " %", said["precision"]),
                            _tile("False alarms", row["false_alarms"], "", said["false_alarms"]),
                        ],
                        className="grid gap-3 sm:grid-cols-3",
                    ),
                ]
            )
        )
    return html.Div(blocks, className="flex flex-col gap-4")


def run_state(
    run: dict | None,
    requirements: list[dict],
    selected: int = 0,
    stopping: int | None = None,
    now: datetime | None = None,
) -> dict:
    """Computes everything the page shows for `run`, keyed by what it updates.

    `selected` is the index of the chosen finding; it is clamped to the findings. `stopping` is the ID of the run
    that **Stop** asked to stop.
    """
    findings = (run or {}).get("findings") or []
    selected = min(max(selected or 0, 0), max(len(findings) - 1, 0))
    active, done = narrate.canvas_state(run)
    steps = [{**s, "key": f"{run['id']}:{s['key']}"} for s in narrate.narrate_run(run)] if run else []
    return {
        "steps": steps,
        "timeline_empty": None if steps else _empty(NO_RUN_YET if run is None else "Waiting for the first step…"),
        "active": active,
        "done": done,
        "running": bool(run) and run["status"] == "running",
        "status": status_pill(run, stopping=bool(run) and stopping == run["id"], now=now),
        "canvas_note": _canvas_note(run, active),
        "findings": findings_view(run, selected),
        "why": why_panel(run, requirements, selected),
        "proposed": proposed_view(run),
        "scores": scores_view(run),
    }


def run_view(state: dict) -> html.Div:
    """Lays out the canvas, the timeline, and the findings column for a `run_state`."""
    canvas = _section(
        "Where this check is",
        "Each stage shows who does it. Select a stage to learn more.",
        [
            WorkflowCanvas(
                id="ai-canvas",
                nodes=narrate.WORKFLOW_NODES,
                edges=narrate.WORKFLOW_EDGES,
                active=state["active"],
                done=state["done"],
                selected=None,
                className="border-0 bg-transparent p-0 py-2",
            ),
            html.Div(state["canvas_note"], id="ai-canvas-note", className="mt-3"),
            html.Div(stage_card(None), id="ai-stage", className="mt-4"),
        ],
        extra=html.Div(
            [actor_badge(label) for label in ("AI proposes", "Code decides", "You approve")],
            className="hidden flex-wrap gap-1.5 sm:flex",
        ),
    )
    timeline = _section(
        "What the agent did",
        "Each card is one step, in order. Headlines come from fixed templates; the model's own words are labeled.",
        [
            html.Div(state["timeline_empty"], id="ai-timeline-empty"),
            StepTimeline(id="ai-timeline", steps=state["steps"], open_keys=[]),
        ],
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
                [html.Div(timeline, className="min-w-0"), side],
                className="grid items-start gap-6 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]",
            ),
        ],
        className="flex flex-col gap-6",
    )


def _field(label: str, control) -> html.Div:
    return html.Div([html.Label(label, className=LABEL), control], className="min-w-0")


def _controls(options: dict, run: dict | None, history: list[dict], running: bool) -> BorderBeam:
    think = dcc.Checklist(
        id="agent-think",
        options=[{"label": " Show thinking", "value": "think"}],
        value=["think"] if run and run.get("think") else [],
        className="jn-switch text-sm text-fg",
    )
    actions = html.Div(
        [
            think,
            html.Div(
                [
                    html.Button(
                        [icon("stop", "size-3.5"), "Stop"],
                        id="agent-stop",
                        n_clicks=0,
                        disabled=not running,
                        className=BUTTON,
                    ),
                    ShimmerButton("Run agent", id="agent-run", n_clicks=0, disabled=running),
                ],
                className="flex items-center gap-3",
            ),
        ],
        className="mt-5 flex flex-wrap items-center justify-between gap-4 border-t border-line pt-4",
    )
    return BorderBeam(
        [
            html.Div(
                [
                    _field(
                        "Capture",
                        dcc.Dropdown(
                            id="agent-capture",
                            options=options["captures"],
                            value=run["capture_id"] if run else None,
                            placeholder="Select a capture",
                            className=_DROPDOWN,
                        ),
                    ),
                    _field(
                        "Use case",
                        dcc.Dropdown(
                            id="agent-requirement",
                            options=options["requirements"],
                            value=run["requirement_id"] if run else None,
                            placeholder="Select a use case",
                            className=_DROPDOWN,
                        ),
                    ),
                    _field(
                        "Model",
                        dcc.Dropdown(
                            id="agent-model",
                            options=options["models"],
                            value=(run or {}).get("model") or options["default_model"],
                            clearable=False,
                            className=_DROPDOWN,
                        ),
                    ),
                    _field(
                        "Earlier runs",
                        dcc.Dropdown(
                            id="agent-history",
                            options=history,
                            value=None,
                            placeholder="Replay an earlier run",
                            className=_DROPDOWN,
                        ),
                    ),
                ],
                className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4",
            ),
            actions,
        ],
        id="ai-beam",
        active=running,
        className="p-5 shadow-sm",
    )


def history_options(runs: list[dict]) -> list[dict]:
    return [
        {"label": f"Run {r['id']} · {r['requirement_id']} · {r['status']} · {r['created']}", "value": r["id"]}
        for r in runs
    ]


def _options(client: ApiClient) -> tuple[dict, list]:
    """Loads the dropdown choices; a failed call leaves its list empty and adds a message."""
    errors = []

    def load(fetch):
        result, alert = _guarded(fetch)
        if alert is not None:
            errors.append(alert)
        return result or []

    captures, requirements, models = load(client.captures), load(client.requirements), load(client.models)
    default = next((m["id"] for m in models if m.get("default")), models[0]["id"] if models else None)
    return {
        "captures": [{"label": f"{c['id']}: {c['name']}", "value": c["id"]} for c in captures],
        "requirements": [
            {"label": f"{r['id']}  {r['title']}", "value": r["id"]} for r in requirements if r.get("drafting") == "now"
        ],
        "requirement_rows": requirements,
        "models": [{"label": m["label"], "value": m["id"]} for m in models],
        "default_model": default,
    }, errors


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
                [html.Span("Go to AI analysis"), icon("arrow", "size-4")],
                href="/ai",
                className="mt-5 inline-flex items-center gap-1.5 rounded-lg bg-violet-600 px-3 py-1.5 text-sm font-medium"
                " text-white hover:bg-violet-500",
            ),
        ],
        className=f"{CARD} mx-auto mt-12 flex max-w-md flex-col items-center px-8 py-10 text-center",
    )


def layout(client: ApiClient, run_id: str | None = None, **_query) -> html.Div:
    """Builds the page. With `run_id`, the page opens that run; a missing run shows a friendly panel."""
    run = None
    if run_id is not None:
        if not str(run_id).isdigit():
            return missing_run(str(run_id))
        try:
            run = client.agent_run(int(run_id))
        except ApiError as exc:
            if exc.status == 404:
                return missing_run(str(run_id))
            return html.Div(error_alert(exc.message))
    options, errors = _options(client)
    history = []
    if run is not None:
        runs, alert = _guarded(lambda: client.agent_runs(run["capture_id"]))
        history = history_options(runs or [])
        errors += [alert] if alert is not None else []
    state = run_state(run, options["requirement_rows"])
    header = html.Div(
        [
            html.Div(
                [
                    html.H1("AI analysis", className="text-2xl font-semibold tracking-tight text-fg"),
                    html.P(
                        "Run the agent on one use case and follow each step in plain language."
                        " The AI proposes, code decides, and you approve.",
                        className="mt-1 max-w-2xl text-sm text-muted",
                    ),
                ]
            ),
            html.Div(state["status"], id="agent-status", className="min-w-0"),
        ],
        className="flex flex-wrap items-end justify-between gap-4",
    )
    return html.Div(
        [
            *errors,
            header,
            _controls(options, run, history, state["running"]),
            run_view(state),
            dcc.Store(id="agent-run-id", data=run["id"] if run else None),
            dcc.Store(id="agent-tick", data=0),
            dcc.Store(id="agent-stopping"),  # ID of the run that Stop asked to stop
            dcc.Store(id="ai-selected", data=0),
            dcc.Store(id="ai-requirements", data=options["requirement_rows"]),
            dcc.Interval(id="agent-poll", interval=1000, disabled=not state["running"]),
        ],
        className="flex flex-col gap-6",
    )


# Wiring

_RUN_OUTPUTS = [
    ("ai-timeline", "steps", "steps"),
    ("ai-timeline-empty", "children", "timeline_empty"),
    ("ai-canvas", "active", "active"),
    ("ai-canvas", "done", "done"),
    ("ai-canvas-note", "children", "canvas_note"),
    ("ai-beam", "active", "running"),
    ("agent-status", "children", "status"),
    ("ai-findings", "children", "findings"),
    ("ai-why", "children", "why"),
    ("agent-proposed", "children", "proposed"),
    ("ai-scores", "children", "scores"),
]


def register(app, client: ApiClient) -> None:
    @app.callback(
        Output("agent-history", "options"),
        Output("alert", "children", allow_duplicate=True),
        Input("agent-capture", "value"),
        Input("agent-run-id", "data"),
        prevent_initial_call=True,
    )
    def history(capture_id, _run_id):
        if not capture_id:
            return [], no_update
        runs, alert = _guarded(lambda: client.agent_runs(capture_id))
        return (no_update, alert) if alert else (history_options(runs), no_update)

    @app.callback(
        Output("agent-run-id", "data"),
        Output("alert", "children", allow_duplicate=True),
        Input("agent-run", "n_clicks"),
        State("agent-capture", "value"),
        State("agent-requirement", "value"),
        State("agent-model", "value"),
        State("agent-think", "value"),
        prevent_initial_call=True,
    )
    def run_agent(clicks, capture_id, requirement_id, model, think):
        if not clicks:
            return no_update, no_update
        run_id, alert = agent.start(client, capture_id, requirement_id, model, bool(think))
        return (no_update, alert) if alert else (run_id, None)

    @app.callback(
        Output("agent-run-id", "data", allow_duplicate=True),
        Input("agent-history", "value"),
        prevent_initial_call=True,
    )
    def replay(run_id):
        return run_id if run_id else no_update

    @app.callback(
        Output("agent-stopping", "data"),
        Output("alert", "children", allow_duplicate=True),
        Input("agent-stop", "n_clicks"),
        State("agent-run-id", "data"),
        prevent_initial_call=True,
    )
    def stop(_clicks, run_id):
        if not _clicked():
            return no_update, no_update
        stopping, alert = agent.stop_run(client, run_id)
        return stopping, alert or no_update

    @app.callback(
        Output("agent-tick", "data"),
        Output("alert", "children", allow_duplicate=True),
        Input({"type": "agent-rule-action", "action": ALL, "rule": ALL, "version": ALL}, "n_clicks"),
        State("agent-tick", "data"),
        prevent_initial_call=True,
    )
    def act_on_rule(_clicks, tick):
        if not _clicked():
            return no_update, no_update
        target = ctx.triggered_id
        alert = agent.rule_action(client, target["action"], target["rule"], target["version"])
        # The Rules page fetches when it opens, so it shows the new status without a refresh.
        return tick + 1, alert or no_update

    @app.callback(
        Output("ai-selected", "data"),
        Input({"type": "ai-finding", "index": ALL}, "n_clicks"),
        prevent_initial_call=True,
    )
    def select_finding(_clicks):
        if not _clicked():
            return no_update
        return ctx.triggered_id["index"]

    @app.callback(Output("ai-stage", "children"), Input("ai-canvas", "selected"), prevent_initial_call=True)
    def show_stage(node_id):
        return stage_card(node_id)

    @app.callback(
        *(Output(ident, prop) for ident, prop, _ in _RUN_OUTPUTS),
        Output("agent-poll", "disabled"),
        Output("agent-run", "disabled"),
        Output("agent-stop", "disabled"),
        Output("alert", "children", allow_duplicate=True),
        Input("agent-run-id", "data"),
        Input("agent-poll", "n_intervals"),
        Input("agent-tick", "data"),
        Input("agent-stopping", "data"),
        Input("ai-selected", "data"),
        State("ai-requirements", "data"),
        prevent_initial_call=True,
    )
    def show_run(run_id, _n, _tick, stopping, selected, requirements):
        """Updates the props of the page's components; it never rebuilds them."""
        nothing = (no_update,) * (len(_RUN_OUTPUTS) + 3)
        if not run_id:
            return *nothing, no_update
        run, alert = _guarded(lambda: client.agent_run(run_id))
        if alert:
            return *nothing, alert
        state = run_state(run, requirements or [], selected or 0, stopping)
        running = state["running"]
        return *(state[key] for _, _, key in _RUN_OUTPUTS), not running, running, not running, no_update
