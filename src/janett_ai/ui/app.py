"""The Dash UI. It holds no logic: every view is built from API responses.

Each callback body is a plain module function that takes an `ApiClient`, so tests call it directly.
`create_dash` wires them to Dash.
"""

import base64

import dash
from dash import Dash, Input, Output, State, ctx, dash_table, dcc, html, no_update

from janett_ai.ui import compare, shell, skills
from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import (
    _CELL,
    _ERROR_ROW,
    _FAIL_ROW,
    _MUTED,
    _clicked,
    _field,
    _guarded,
    _render,
    error_alert,
    query_int,
)
from janett_ai.ui.pages import ai, home, manual, new_check, rules

FAULTS = list(new_check.FAULTS)


# Callback bodies


def upload_capture(client: ApiClient, contents: str, filename: str) -> tuple[int | None, html.Div | None]:
    """Uploads a pcap that Dash's `Upload` delivered as a data URL."""
    data = base64.b64decode(contents.split(",", 1)[1])
    result, alert = _guarded(lambda: client.upload(filename, data))
    return (result["id"] if result else None), alert


def generate_capture(client: ApiClient, faults: list[str]) -> tuple[int | None, html.Div | None]:
    """Generates a demo capture with the chosen faults."""
    result, alert = _guarded(lambda: client.generate(faults))
    return (result["id"] if result else None), alert


def run_capture(client: ApiClient, capture_id: int) -> tuple[int | None, html.Div | None]:
    """Runs the approved rules over a capture; returns the run ID for the run picker."""
    result, alert = _guarded(lambda: client.run(capture_id))
    return (result["id"] if result else None), alert


def run_and_select(client: ApiClient, capture_id: int):
    """Runs a capture and returns `(options, value, alert)` for the run picker.

    Dash 4.5's Dropdown clears a value that isn't in its options, so the
    options that hold the new run come back with it, in one response.
    On an API error, the picker is left alone.
    """
    run_id, alert = run_capture(client, capture_id)
    if run_id is None:
        return no_update, no_update, alert
    options, options_alert = run_options(client)
    if options_alert is not no_update:
        return no_update, no_update, options_alert
    return options, run_id, None


def render_captures(client: ApiClient):
    return _render(lambda: captures_view(client))


def render_results(client: ApiClient, run_id: int | None):
    if not run_id:
        return html.P("Run a capture to see results.", style=_MUTED), no_update
    return _render(lambda: results_view(client, run_id))


def run_options(client: ApiClient):
    """Lists every run for the run picker, newest first."""
    runs, alert = _guarded(client.runs)
    if alert:
        return no_update, alert
    return [
        {"label": f"Run {r['id']} (capture {r['capture_id']}, {r['created']})", "value": r["id"]} for r in runs
    ], no_update


# Views


def captures_view(client: ApiClient) -> html.Div:
    captures = client.captures()
    if not captures:
        return html.P("No captures yet. Upload a pcap or generate a demo capture.", style=_MUTED)
    header = html.Tr([html.Th(h, style=_CELL) for h in ("ID", "Name", "Created", "Size (bytes)")])
    rows = [
        html.Tr(
            [
                html.Td(c["id"], style=_CELL),
                html.Td(c["name"] + (" (planted faults)" if c["has_planted"] else ""), style=_CELL),
                html.Td(c["created"], style=_CELL),
                html.Td(c["size"], style=_CELL),
            ]
        )
        for c in captures
    ]
    return html.Table([html.Thead(header), html.Tbody(rows)])


def _explanation_panel(rule_id: str | None, explanation: str | None, failing: bool) -> html.Div:
    """Shows a row's explanation. **Explain** is always in the panel, hidden when unused, because the callback
    that shows explanations reads it: a missing input is a browser error."""
    ask = failing and not explanation
    button = html.Button("Explain", id="explain-btn", n_clicks=0, hidden=not ask)
    if not failing:
        return html.Div([html.P("Select a failing row to see its explanation.", style=_MUTED), button])
    if explanation:
        return html.Div([html.Div(f"Explanation for {rule_id}"), html.P(explanation), button])
    return html.Div([html.P(f"No explanation yet for {rule_id}.", style=_MUTED), button])


def results_view(client: ApiClient, run_id: int) -> html.Div:
    run, rules = client.get_run(run_id), client.rules()
    cites = {(r["id"], r["version"]): r["cites"] for r in rules}
    rows = [
        {
            "rule_id": v["rule_id"],
            "cites": ", ".join(cites.get((v["rule_id"], v["rule_version"]), [])),
            "outcome": v["outcome"],
            "checked": v["checked"],
            "failed": v["failed"],
            "detail": v["detail"],
            "explanation": v.get("explanation") or "",
        }
        for v in run["verdicts"]
    ]
    columns = [
        {"name": "Rule", "id": "rule_id"},
        {"name": "Cited requirement", "id": "cites"},
        {"name": "Outcome", "id": "outcome"},
        {"name": "Checked", "id": "checked"},
        {"name": "Failed", "id": "failed"},
        {"name": "Detail", "id": "detail"},
    ]
    parts: list = [
        html.P(f"Run {run['id']} on capture {run['capture_id']}", style=_MUTED),
        dash_table.DataTable(
            id="results-table",
            columns=columns,
            data=rows,
            row_selectable="single",
            selected_rows=[],
            style_cell=_CELL,
            style_data_conditional=[_FAIL_ROW, _ERROR_ROW],
        ),
        html.Div(_explanation_panel(None, None, False), id="explain-panel", style={"margin": "12px 0"}),
    ]
    if run.get("score") is not None:
        parts += [
            html.H4("Score against planted faults"),
            dash_table.DataTable(
                id="score-table",
                columns=[
                    {"name": "Requirement", "id": "requirement"},
                    {"name": "Planted", "id": "planted"},
                    {"name": "Detected", "id": "detected"},
                    {"name": "False alarms", "id": "false_alarms"},
                ],
                data=run["score"],
                style_cell=_CELL,
            ),
        ]
    return html.Div(parts)


def explain_selected(
    client: ApiClient, run_id: int, rows: list[dict], selected: list[int], explain_now: bool
) -> tuple[html.Div, html.Div | None]:
    """Shows the explanation of the selected row; calls the API first when `explain_now` is set."""
    if not selected:
        return _explanation_panel(None, None, False), None
    row = rows[selected[0]]
    if row["outcome"] != "fail":
        return _explanation_panel(None, None, False), None
    explanation = row["explanation"]
    alert = None
    if explain_now:
        explanation, alert = _guarded(lambda: client.explain(run_id, row["rule_id"]))
    return _explanation_panel(row["rule_id"], explanation, True), alert


# Wiring


def _legacy_page(title: str, description: str, body) -> html.Div:
    """Wraps a screen that keeps its slice 2 controls in the new page frame."""
    return html.Div(
        [
            html.H1(title, className="text-2xl font-semibold tracking-tight text-fg"),
            html.P(description, className="mt-1 text-sm text-muted"),
            html.Div(body, className="jn-legacy mt-6"),
        ]
    )


def captures_layout(**_query) -> html.Div:
    return _legacy_page(
        "Captures",
        "Upload a DIS network capture, or generate a demo capture with planted faults.",
        [
            dcc.Upload(html.Button("Upload a pcap"), id="upload", accept=".pcap,.cap", style={"margin": "8px 0"}),
            _field(
                "Generate a demo capture with these faults",
                dcc.Checklist(id="faults", options=FAULTS, value=[], inline=True, labelStyle={"marginRight": "16px"}),
            ),
            html.Button("Generate capture", id="generate", n_clicks=0),
            html.H3("Captures"),
            html.Div(id="captures-table"),
        ],
    )


def skills_layout(**_query) -> html.Div:
    return _legacy_page("Skills", "The reviewed instruction sheets that brief the agent.", skills.layout())


# Applies the stored theme before the first paint, so a light-theme reload doesn't flash dark. Dash's local
# `dcc.Store` keeps its value as JSON under the store's ID.
_THEME_SCRIPT = """<script>
try {
  if (JSON.parse(localStorage.getItem("theme")) === "light") {
    document.documentElement.setAttribute("data-theme", "light");
  }
} catch (e) {}
</script>"""


class _Dash(Dash):
    """Dash with the dev tools' version check off, so debug mode makes no browser call to plotly.com."""

    def enable_dev_tools(self, *args, **kwargs) -> bool:
        debug = super().enable_dev_tools(*args, **kwargs)
        self._dev_tools["disable_version_check"] = True
        return debug


def create_dash(client: ApiClient) -> Dash:
    app = _Dash(__name__, use_pages=True, pages_folder="", suppress_callback_exceptions=True, title="Janett AI")
    app.index_string = app.index_string.replace("{%css%}", _THEME_SCRIPT + "\n        {%css%}", 1)

    def ai_layout(run_id: str | None = None, **query):
        return ai.layout(client, run_id, **query)

    dash.register_page(
        "home", path="/", name="Home", title="Janett AI", layout=lambda **query: home.layout(client, **query)
    )
    dash.register_page(
        "new",
        path="/new",
        name="New check",
        title="New check · Janett AI",
        layout=lambda **q: new_check.layout(client, **q),
    )
    dash.register_page("ai", path="/ai", name="AI analysis", title="AI analysis · Janett AI", layout=ai_layout)
    dash.register_page(
        "runs", path_template="/runs/<run_id>", name="AI analysis", title="Agent run · Janett AI", layout=ai_layout
    )

    def compare_layout(capture: str | None = None, **_query) -> html.Div:
        captures, alerts = compare.choices(client)
        return _legacy_page(
            "Compare",
            "Manual review, the AI agent, and the approved rules side by side.",
            [*alerts, compare.layout(captures, query_int(capture))],
        )

    for module, name, page_layout in (
        ("captures", "Captures", captures_layout),
        ("manual", "Manual review", lambda **query: manual.page_layout(client, **query)),
        ("compare", "Compare", compare_layout),
        ("skills", "Skills", skills_layout),
        ("rules", "Rules", lambda **query: rules.layout(client, **query)),
    ):
        dash.register_page(module, path=f"/{module}", name=name, title=f"{name} · Janett AI", layout=page_layout)
    app.layout = shell.layout

    shell.register(app)
    home.register(app, client)
    new_check.register(app, client)
    manual.register(app, client)
    rules.register(app, client)
    ai.register(app, client)
    skills.register(app, client)
    compare.register(app, client)

    @app.callback(
        Output("captures-table", "children", allow_duplicate=True),
        Output("alert", "children"),
        Input("upload", "contents"),
        Input("generate", "n_clicks"),
        State("upload", "filename"),
        State("faults", "value"),
        prevent_initial_call=True,
    )
    def capture_actions(contents, _generate, filename, faults):
        trigger = ctx.triggered_id
        if trigger == "upload" and contents:
            _, alert = upload_capture(client, contents, filename or "upload.pcap")
        elif trigger == "generate" and _clicked():
            _, alert = generate_capture(client, faults or [])
        else:
            return no_update, no_update
        # Renders the table here rather than through a store: a page's first render waits on every callback
        # that writes a store it reads, and this one returns nothing until you act.
        body, render_alert = render_captures(client)
        return body, alert or (None if render_alert is no_update else render_alert)

    @app.callback(
        Output("compare-refresh", "data"),
        Output("alert", "children", allow_duplicate=True),
        Output("run-select", "options", allow_duplicate=True),
        Output("run-select", "value"),
        Input("compare-run", "n_clicks"),
        State("compare-capture", "value"),
        State("compare-refresh", "data"),
        prevent_initial_call=True,
    )
    def run_rules(_clicks, capture_id, refresh):
        if not _clicked():
            return (no_update,) * 4
        if not capture_id:
            return no_update, error_alert("Choose a capture first."), no_update, no_update
        options, run_id, alert = run_and_select(client, capture_id)
        if alert is not None:
            return no_update, alert, no_update, no_update
        return refresh + 1, None, options, run_id

    @app.callback(
        Output("captures-table", "children"),
        Output("alert", "children", allow_duplicate=True),
        # Fires when the page mounts, so the table loads every time the page opens.
        Input("captures-table", "id"),
        prevent_initial_call="initial_duplicate",
    )
    def captures_body(_id):
        return render_captures(client)

    @app.callback(
        Output("run-select", "options"),
        Output("alert", "children", allow_duplicate=True),
        Input("compare-refresh", "data"),
        prevent_initial_call="initial_duplicate",
    )
    def picker_options(_refresh):
        return run_options(client)

    @app.callback(
        Output("results-body", "children"),
        Output("alert", "children", allow_duplicate=True),
        Input("run-select", "value"),
        prevent_initial_call="initial_duplicate",
    )
    def results_body(run_id):
        return render_results(client, run_id)

    @app.callback(
        Output("explain-panel", "children"),
        Output("alert", "children", allow_duplicate=True),
        Input("results-table", "selected_rows"),
        Input("explain-btn", "n_clicks"),
        State("results-table", "data"),
        State("run-select", "value"),
        prevent_initial_call=True,
    )
    def show_explanation(selected, _explain, rows, run_id):
        return explain_selected(client, run_id, rows, selected or [], ctx.triggered_id == "explain-btn" and _clicked())

    @app.callback(
        Output("download", "data"),
        Output("alert", "children", allow_duplicate=True),
        Input("export-json", "n_clicks"),
        Input("export-csv", "n_clicks"),
        State("run-select", "value"),
        prevent_initial_call=True,
    )
    def export(_json, _csv, run_id):
        if not (run_id and _clicked()):
            return no_update, no_update
        fmt = "json" if ctx.triggered_id == "export-json" else "csv"
        text, alert = _guarded(lambda: client.export(run_id, fmt))
        if alert:
            return no_update, alert
        return {"content": text, "filename": f"run-{run_id}.{fmt}"}, no_update

    @app.callback(
        Output("alert", "children", allow_duplicate=True), Input("alert-dismiss", "n_clicks"), prevent_initial_call=True
    )
    def dismiss(clicks):
        return None if clicks else no_update

    return app
