"""The Compare page: manual review, the AI agent, and the approved rules side by side, per requirement.

A summary card says how each checked requirement went, in one sentence. The table under it shows recall, precision,
and time for each side, and every number explains itself on hover. The approved rules run section runs the rules
and shows each verdict, with an explanation for a failing row.

The views live in `janett_ai.ui.pages.compare_views`.
"""

from dash import Input, Output, State, ctx, dash_table, dcc, html, no_update

from janett_ai.ui.citations import citation_panel, register_citations
from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import (
    BUTTON,
    BUTTON_PRIMARY,
    CARD,
    LABEL,
    SECTION_HINT,
    SECTION_TITLE,
    _clicked,
    _guarded,
    _render,
    error_alert,
    query_int,
)
from janett_ai.ui.inspector import inspector_panel, register_inspector
from janett_ai.ui.pages.compare_views import (
    HIDDEN,
    NO_RUN_SELECTED,
    PICK_CAPTURE,
    compare_view,
    explanation_view,
    results_rows,
    results_summary,
    row_citations,
    row_packets,
)

_DROPDOWN = "jn-dropdown"
_TABLE_WRAP = "mt-4 overflow-hidden rounded-lg border border-line"
# Row highlights for the verdicts: red and amber mixed into the surface color, so they read in both themes. They
# stay opaque, because the table colors a hovered row underneath its cells.
_FAIL_ROW = {
    "if": {"filter_query": "{outcome} = fail"},
    "backgroundColor": "color-mix(in oklab, oklch(63.7% 0.237 25.331) 16%, var(--jn-surface))",
}
_ERROR_ROW = {
    "if": {"filter_query": "{outcome} = error"},
    "backgroundColor": "color-mix(in oklab, oklch(76.9% 0.188 70.08) 18%, var(--jn-surface))",
}
_COLUMNS = [
    {"name": "Rule", "id": "rule_id"},
    {"name": "Requirement (use case)", "id": "cites"},
    {"name": "Outcome", "id": "outcome"},
    {"name": "Checked", "id": "checked"},
    {"name": "Failed", "id": "failed"},
    {"name": "Not evaluated", "id": "not_evaluated_text"},
    {"name": "Detail", "id": "detail"},
]


# Callback bodies


def render_compare(client: ApiClient, capture_id: int | None, usecase: str | None = None):
    """Renders the summary and the table for a capture; returns `(body, alert)`."""
    if not capture_id:
        return html.P(PICK_CAPTURE, className="text-sm text-muted"), no_update
    return _render(lambda: compare_view(client.compare(capture_id), usecase))


def run_capture(client: ApiClient, capture_id: int) -> tuple[int | None, html.Div | None]:
    """Runs the approved rules over a capture; returns the run ID for the run picker."""
    result, alert = _guarded(lambda: client.run(capture_id))
    return (result["id"] if result else None), alert


def run_options(client: ApiClient):
    """Lists every run for the run picker, newest first."""
    runs, alert = _guarded(client.runs)
    if alert:
        return no_update, alert
    return [
        {"label": f"Run {r['id']} (capture {r['capture_id']}, {r['created']})", "value": r["id"]} for r in runs
    ], no_update


def run_and_select(client: ApiClient, capture_id: int):
    """Runs a capture and returns `(options, value, alert)` for the run picker.

    Dash 4.5's Dropdown clears a value that isn't in its options, so the options that hold the new run come back
    with it, in one response. On an API error, the picker is left alone.
    """
    run_id, alert = run_capture(client, capture_id)
    if run_id is None:
        return no_update, no_update, alert
    options, options_alert = run_options(client)
    if options_alert is not no_update:
        return no_update, no_update, options_alert
    return options, run_id, None


def render_results(client: ApiClient, run_id: int | None):
    """Renders a run's verdicts. Returns `(summary, table rows, table class, alert)`.

    Without a run, the table hides. On an API error, everything but the alert is left alone.
    """
    if not run_id:
        return html.P(NO_RUN_SELECTED, className="text-sm text-muted"), [], HIDDEN, no_update
    data, alert = _guarded(lambda: (client.get_run(run_id), client.rules()))
    if alert:
        return no_update, no_update, no_update, alert
    run, rules = data
    return results_summary(run), results_rows(run, rules), _TABLE_WRAP, no_update


def explain_selected(client: ApiClient, run_id: int, rows: list[dict], selected: list[int], explain_now: bool):
    """Shows the explanation of the selected row; calls the API first when `explain_now` is set.

    Returns `(panel, hide the Explain button, alert)`.
    """
    row = rows[selected[0]] if selected and rows and selected[0] < len(rows) else None
    if row is None:
        return *explanation_view(None, None, False), None
    if row["outcome"] != "fail":
        return *explanation_view(row["rule_id"], None, False, citations=row_citations(row)), None
    explanation, alert = row["explanation"], None
    if explain_now:
        explanation, alert = _guarded(lambda: client.explain(run_id, row["rule_id"]))
    return *explanation_view(
        row["rule_id"], explanation, True, row.get("capture_id"), row_packets(row), row_citations(row)
    ), alert


# Layout


def choices(client: ApiClient) -> tuple[list[dict], list]:
    """Loads the capture choices; returns `(options, alerts)`."""
    captures, alert = _guarded(client.captures)
    return [{"label": f"{c['id']}: {c['name']}", "value": c["id"]} for c in captures or []], [alert] if alert else []


def _section(title: str, hint: str, body: list, ident: str | None = None) -> html.Section:
    section = html.Section(
        [
            html.H2(title, className=SECTION_TITLE),
            html.P(hint, className=SECTION_HINT),
            html.Div(body, className="mt-4"),
        ],
        className=f"{CARD} p-5",
    )
    if ident:
        section.id = ident
    return section


def _results_table() -> dash_table.DataTable:
    return dash_table.DataTable(
        id="results-table",
        columns=_COLUMNS,
        data=[],
        row_selectable="single",
        selected_rows=[],
        # Inline styles, because the table's own stylesheet outranks the app's layered styles. The color tokens
        # follow the theme.
        style_cell={
            "textAlign": "left",
            "padding": "8px 12px",
            "fontFamily": "var(--font-sans)",
            "fontSize": "13px",
            "whiteSpace": "normal",
            "backgroundColor": "var(--jn-surface)",
            "color": "var(--jn-fg)",
            "border": "none",
            "borderBottom": "1px solid var(--jn-line)",
        },
        style_cell_conditional=[
            {"if": {"column_id": c}, "fontFamily": "var(--font-mono)"} for c in ("rule_id", "cites", "detail")
        ],
        style_header={
            "fontFamily": "var(--font-sans)",
            "fontWeight": 600,
            "backgroundColor": "var(--jn-raised)",
            "color": "var(--jn-muted)",
        },
        style_data_conditional=[_FAIL_ROW, _ERROR_ROW],
    )


def layout(capture_options: list[dict] | None = None, capture_id: int | None = None, usecase: str | None = None):
    """Builds the page body. `capture_id` and `usecase` come from the query string, as the New check wizard sends."""
    capture_options = capture_options or []
    # The page fills its choices when it renders: a Dropdown drops a persisted value that isn't in its options,
    # so options that a callback loads later would lose the remembered capture. A `capture_id` from the query
    # string differs from the persisted original, so it wins over the remembered choice.
    if not any(o["value"] == capture_id for o in capture_options):
        capture_id = None
    picker = html.Div(
        [
            html.Label("Capture", className=LABEL),
            dcc.Dropdown(
                id="compare-capture",
                options=capture_options,
                value=capture_id,
                placeholder="Select a capture",
                className=_DROPDOWN,
                persistence=True,
                persistence_type="session",
            ),
        ],
        className="max-w-md",
    )
    rules_run = _section(
        "Approved rules run",
        "Code runs only the rules you approved. Select a failing row to see why it failed.",
        [
            html.Div(
                [
                    html.Button("Run approved rules", id="compare-run", n_clicks=0, className=BUTTON_PRIMARY),
                    html.Div(
                        dcc.Dropdown(
                            id="run-select", options=[], placeholder="Or pick an earlier run", className=_DROPDOWN
                        ),
                        className="min-w-64 flex-1",
                    ),
                    html.Div(
                        [
                            html.Button("Export JSON", id="export-json", n_clicks=0, className=BUTTON),
                            html.Button("Export CSV", id="export-csv", n_clicks=0, className=BUTTON),
                        ],
                        className="flex gap-2",
                    ),
                    dcc.Download(id="download"),
                ],
                className="flex flex-wrap items-center gap-3",
            ),
            html.Div(id="results-body", className="mt-4"),
            html.Div(
                [
                    _results_table(),
                    # The explanation callback reads Explain, so it is always here: a missing input is a browser
                    # error. It shows only for a failing row without an explanation.
                    html.Div(
                        [
                            html.Div(explanation_view(None, None, False)[0], id="explain-panel", className="min-w-0"),
                            html.Button("Explain", id="explain-btn", n_clicks=0, hidden=True, className=BUTTON),
                        ],
                        className="flex items-start justify-between gap-3 border-t border-line bg-surface px-4 py-3",
                    ),
                ],
                id="results-table-wrap",
                className=HIDDEN,
            ),
        ],
    )
    return html.Div(
        [
            picker,
            dcc.Store(id="compare-refresh", data=0),
            dcc.Store(id="compare-usecase", data=usecase),
            html.Div(id="compare-body"),
            rules_run,
            inspector_panel("compare"),
            citation_panel("compare-cite"),
        ],
        className="flex flex-col gap-6",
    )


def page_layout(client: ApiClient, capture: str | None = None, usecase: str | None = None, **_query) -> html.Div:
    """Builds `/compare`. It reads `capture` and `usecase` from the query string."""
    captures, alerts = choices(client)
    return html.Div(
        [
            *alerts,
            html.Div(
                [
                    html.H1("Compare", className="text-2xl font-semibold tracking-tight text-fg"),
                    html.P(
                        "See how manual review, the AI agent, and the approved rules did on the same capture.",
                        className="mt-1 max-w-2xl text-sm text-muted",
                    ),
                ]
            ),
            layout(captures, query_int(capture), usecase or None),
        ],
        className="flex flex-col gap-6",
    )


# Wiring


def register(app, client: ApiClient) -> None:
    register_inspector(app, client, "compare")
    register_citations(app, client, "compare-cite")

    @app.callback(
        Output("compare-body", "children"),
        Output("alert", "children", allow_duplicate=True),
        Input("compare-capture", "value"),
        Input("compare-refresh", "data"),
        State("compare-usecase", "data"),
        prevent_initial_call="initial_duplicate",
    )
    def body(capture_id, _refresh, usecase):
        return render_compare(client, capture_id, usecase)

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
        Output("run-select", "options"),
        Output("alert", "children", allow_duplicate=True),
        Input("compare-refresh", "data"),
        prevent_initial_call="initial_duplicate",
    )
    def picker_options(_refresh):
        return run_options(client)

    @app.callback(
        Output("results-body", "children"),
        Output("results-table", "data"),
        Output("results-table", "selected_rows"),
        Output("results-table-wrap", "className"),
        Output("alert", "children", allow_duplicate=True),
        Input("run-select", "value"),
        prevent_initial_call="initial_duplicate",
    )
    def results_body(run_id):
        summary, rows, wrap, alert = render_results(client, run_id)
        # A new run clears the selection, which resets the explanation.
        return summary, rows, [] if rows is not no_update else no_update, wrap, alert

    @app.callback(
        Output("explain-panel", "children"),
        Output("explain-btn", "hidden"),
        Output("alert", "children", allow_duplicate=True),
        Input("results-table", "selected_rows"),
        Input("explain-btn", "n_clicks"),
        State("results-table", "data"),
        State("run-select", "value"),
        prevent_initial_call=True,
    )
    def show_explanation(selected, _explain, rows, run_id):
        explain_now = ctx.triggered_id == "explain-btn" and _clicked()
        return explain_selected(client, run_id, rows or [], selected or [], explain_now)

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
