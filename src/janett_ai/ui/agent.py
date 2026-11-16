"""The AI analysis screen: run the agent on a requirement, watch its trace, and review the rules it proposes."""

import json
from datetime import UTC, datetime

from dash import ALL, Input, Output, State, ctx, dash_table, dcc, html, no_update

from janett_ai.core.agent.loop import MAX_STEPS
from janett_ai.ui import manual
from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import _CELL, _MUTED, _clicked, _field, _guarded, _render, error_alert

RESULT_LIMIT = 2000
NO_FINDINGS = "The agent reported no findings."
NO_CHOICE = "Choose a capture, a requirement, and a model first."
NO_RUN = "Choose a run first."
STOPPING = "Stopping… (takes effect after the current step)"
_CARD = {"border": "1px solid #ddd", "padding": "8px 12px", "margin": "8px 0", "borderRadius": "4px"}
_ERROR_CARD = {**_CARD, "background": "#fde8e8", "borderColor": "#e0a0a0", "color": "#8a1c1c"}
_PRE = {"whiteSpace": "pre-wrap", "margin": "4px 0", "fontSize": "0.9em"}


# Pure helpers


def _json(value: object) -> str:
    return json.dumps(value, indent=2, default=str)


def _truncate(text: str) -> str:
    return text if len(text) <= RESULT_LIMIT else text[:RESULT_LIMIT] + "…"


def _step_card(step: dict) -> html.Div:
    kind, content = step["kind"], step["content"]
    header = html.Strong(f"Step {step['step']} · {kind}")
    if kind == "error":
        return html.Div([header, html.P(content.get("message", ""))], style=_ERROR_CARD)
    if kind == "tool":
        body = [
            html.P(["Tool: ", html.Code(content.get("name", ""))]),
            html.Pre(_json(content.get("arguments")), style=_PRE),
            html.Pre(_truncate(_json(content.get("result"))), style=_PRE),
        ]
        return html.Div([header, *body], style=_CARD)
    body = []
    if content.get("thinking"):
        body.append(html.Details([html.Summary("Thinking"), html.Pre(content["thinking"], style=_PRE)]))
    if content.get("text"):
        body.append(html.P(content["text"]))
    calls = content.get("tool_calls") or []
    if calls:
        items = [html.Li(html.Code(f"{c['name']}({json.dumps(c.get('arguments'))})")) for c in calls]
        body.append(html.Div(["Called:", html.Ul(items)]))
    return html.Div([header, *body], style=_CARD)


def trace_view(steps: list[dict]) -> html.Div:
    """Shows each step of the run as a card; a result longer than 2000 characters is cut."""
    return html.Div([_step_card(s) for s in steps])


def _elapsed(created: str, now: datetime) -> int:
    start = datetime.strptime(created, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    return max(0, round((now - start).total_seconds()))


def status_line(run: dict, now: datetime | None = None, stopping: bool = False) -> str:
    """Summarizes the run's status.

    `now` is the clock for a running run's elapsed time. `stopping` is true after
    **Stop** succeeds, and shows until the run ends.
    """
    status = run["status"]
    if status == "running" and stopping:
        return STOPPING
    if status == "running":
        step = sum(1 for s in run.get("steps") or [] if s["kind"] == "model")
        elapsed = _elapsed(run["created"], now or datetime.now(UTC))
        return f"Running: step {step} of {MAX_STEPS} · {elapsed} s"
    if status == "done":
        count = len(run.get("findings") or [])
        return f"Done in {round(run.get('seconds') or 0)} s · {count} {'finding' if count == 1 else 'findings'}"
    return f"{status.capitalize()}: {run.get('error') or 'no details'}"


def findings_view(run: dict) -> html.Div:
    """Shows the findings, the summary, and the score. The score appears only for a finished run."""
    status = run["status"]
    if status == "running":
        return html.Div()
    findings = run.get("findings") or []
    parts: list = []
    if findings:
        rows = [
            {
                "requirement": f["requirement"],
                "rule": f"{f['rule_id']} v{f['rule_version']}" if f.get("rule_id") else "",
                "packets": ", ".join(map(str, f["packets"])),
                "note": f.get("note") or "",
            }
            for f in findings
        ]
        columns = [
            {"name": "Requirement", "id": "requirement"},
            {"name": "Rule", "id": "rule"},
            {"name": "Packets", "id": "packets"},
            {"name": "Explanation", "id": "note"},
        ]
        parts.append(dash_table.DataTable(id="agent-findings-table", columns=columns, data=rows, style_cell=_CELL))
    elif status == "done":
        parts.append(html.P(NO_FINDINGS, style=_MUTED))
    if run.get("summary"):
        parts.append(html.P(run["summary"]))
    if status == "done":
        parts.append(manual.score_table(run.get("score"), "agent-score-table"))
    return html.Div(parts)


def _rule_button(label: str, action: str, rule: dict, enabled: bool) -> html.Button:
    ident = {"type": "agent-rule-action", "action": action, "rule": rule["rule_id"], "version": rule["version"]}
    return html.Button(label, id=ident, n_clicks=0, disabled=not enabled, style={"marginLeft": "8px"})


def proposed_view(run: dict) -> html.Div:
    """Lists the rules the run proposed, each with Review and Approve buttons."""
    proposed = run.get("proposed") or []
    if not proposed:
        return html.Div()
    items = [
        html.Li(
            [
                html.Span(f"{r['rule_id']} v{r['version']} · {r['kind']} · {r['status']}"),
                _rule_button("Review", "review", r, r["status"] == "draft"),
                _rule_button("Approve", "approve", r, r["status"] == "reviewed"),
            ]
        )
        for r in proposed
    ]
    return html.Div([html.H4("Proposed rules"), html.Ul(items)])


def start(
    client: ApiClient, capture_id: int | None, requirement_id: str | None, model: str | None, think: bool
) -> tuple[int | None, html.Div | None]:
    """Starts a run; returns its ID, or no ID and an alert."""
    if not (capture_id and requirement_id and model):
        return None, error_alert(NO_CHOICE)
    run, alert = _guarded(lambda: client.start_agent(capture_id, requirement_id, model, think))
    return (None, alert) if alert else (run["id"], None)


def stop_run(client: ApiClient, run_id: int | None) -> tuple[int | object, html.Div | None]:
    """Asks the run to stop; returns the run ID to mark as stopping, or `no_update` and an alert."""
    if not run_id:
        return no_update, error_alert(NO_RUN)
    _, alert = _guarded(lambda: client.stop_agent(run_id))
    return (no_update, alert) if alert else (run_id, None)


def rule_action(client: ApiClient, action: str, rule_id: str, version: int) -> html.Div | None:
    """Reviews or approves a proposed rule; returns an alert when the API refuses."""
    call = client.review if action == "review" else client.approve
    _, alert = _guarded(lambda: call(rule_id, version))
    return alert


def render_run(
    client: ApiClient, run_id: int, now: datetime | None = None, stopping: int | None = None
) -> tuple[list, bool]:
    """Returns the status, trace, proposed, and findings views, and whether the run is still running.

    `stopping` is the ID of the run that **Stop** asked to stop, if any.
    """
    run = client.agent_run(run_id)
    running = run["status"] == "running"
    views = [
        html.P(status_line(run, now, stopping=stopping == run_id), style={"fontWeight": "bold"}),
        trace_view(run.get("steps") or []),
        proposed_view(run),
        findings_view(run),
    ]
    return views, running


# Wiring


def layout() -> html.Div:
    return html.Div(
        [
            _field("Capture", dcc.Dropdown(id="agent-capture", options=[], placeholder="Select a capture")),
            _field("Requirement", dcc.Dropdown(id="agent-requirement", options=[], placeholder="Select a requirement")),
            _field("Model", dcc.Dropdown(id="agent-model", options=[], clearable=False)),
            dcc.Checklist(id="agent-think", options=[{"label": "Show thinking", "value": "think"}], value=[]),
            html.Div(
                [
                    html.Button("Run agent", id="agent-run", n_clicks=0),
                    html.Button("Stop", id="agent-stop", n_clicks=0, style={"marginLeft": "8px"}),
                ],
                style={"margin": "8px 0"},
            ),
            _field("Earlier runs", dcc.Dropdown(id="agent-history", options=[], placeholder="Replay an earlier run")),
            dcc.Store(id="agent-run-id"),
            dcc.Store(id="agent-tick", data=0),
            dcc.Store(id="agent-stopping"),  # ID of the run that Stop asked to stop
            dcc.Interval(id="agent-poll", interval=1000, disabled=True),
            html.Div(id="agent-status"),
            html.Div(id="agent-trace"),
            html.Div(id="agent-proposed"),
            html.Div(id="agent-findings"),
        ]
    )


def register(app, client: ApiClient) -> None:
    @app.callback(
        Output("agent-capture", "options"),
        Output("agent-requirement", "options"),
        Output("agent-model", "options"),
        Output("agent-model", "value"),
        Output("alert", "children", allow_duplicate=True),
        Input("tabs", "value"),
        State("agent-model", "value"),
        prevent_initial_call="initial_duplicate",
    )
    def options(tab, chosen):
        if tab != "ai":
            return (no_update,) * 5
        loaded = []
        for fetch in (client.captures, client.requirements, client.models):
            result, alert = _guarded(fetch)
            if alert:
                return (no_update,) * 4 + (alert,)
            loaded.append(result)
        captures, requirements, models = loaded
        default = next((m["id"] for m in models if m.get("default")), models[0]["id"] if models else None)
        return (
            [{"label": f"{c['id']}: {c['name']}", "value": c["id"]} for c in captures],
            [{"label": f"{r['id']}  {r['title']}", "value": r["id"]} for r in requirements if r["drafting"] == "now"],
            [{"label": m["label"], "value": m["id"]} for m in models],
            no_update if chosen else default,
            no_update,
        )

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
        if alert:
            return no_update, alert
        labels = [
            {"label": f"#{r['id']} {r['requirement_id']} · {r['status']} · {r['created']}", "value": r["id"]}
            for r in runs
        ]
        return labels, no_update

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
    def run_agent(_clicks, capture_id, requirement_id, model, think):
        if not _clicked():
            return no_update, no_update
        run_id, alert = start(client, capture_id, requirement_id, model, bool(think))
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
        stopping, alert = stop_run(client, run_id)
        return stopping, alert or no_update

    @app.callback(
        Output("agent-tick", "data"),
        Output("refresh", "data", allow_duplicate=True),
        Output("alert", "children", allow_duplicate=True),
        Input({"type": "agent-rule-action", "action": ALL, "rule": ALL, "version": ALL}, "n_clicks"),
        State("agent-tick", "data"),
        State("refresh", "data"),
        prevent_initial_call=True,
    )
    def act_on_rule(_clicks, tick, refresh):
        if not _clicked():
            return no_update, no_update, no_update
        target = ctx.triggered_id
        alert = rule_action(client, target["action"], target["rule"], target["version"])
        # Bumping refresh re-renders the Rules tab with the rule's new status.
        return tick + 1, (refresh or 0) + 1, alert or no_update

    @app.callback(
        Output("agent-status", "children"),
        Output("agent-trace", "children"),
        Output("agent-proposed", "children"),
        Output("agent-findings", "children"),
        Output("agent-poll", "disabled"),
        Output("alert", "children", allow_duplicate=True),
        Input("agent-run-id", "data"),
        Input("agent-poll", "n_intervals"),
        Input("agent-tick", "data"),
        Input("agent-stopping", "data"),
        prevent_initial_call=True,
    )
    def show_run(run_id, _n, _tick, stopping):
        if not run_id:
            return no_update, no_update, no_update, no_update, True, no_update
        rendered, alert = _render(lambda: render_run(client, run_id, stopping=stopping))
        if alert is not no_update:
            return no_update, no_update, no_update, no_update, no_update, alert
        views, running = rendered
        return *views, not running, no_update
