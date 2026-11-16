"""The Compare screen: manual review, AI agent, and approved rules side by side, per requirement."""

from dash import Input, Output, dcc, html, no_update

from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import _CELL, _MUTED, _field, _guarded, _render
from janett_ai.ui.manual import NO_GROUND_TRUTH, _percent

NOT_RUN = "Not run"
_GROUPS = [("manual", "Manual"), ("ai", "AI agent"), ("rules", "Approved rules")]
_GROUP_CELL = {**_CELL, "textAlign": "center", "borderLeft": "1px solid #ccc"}
_SIDE_CELL = {**_CELL, "borderLeft": "1px solid #ccc"}


# Pure helpers


def format_seconds(seconds: float | None) -> str:
    """Formats a duration as "2 min 20 s", "45 s", or "—" when unknown."""
    if seconds is None:
        return "—"
    total = round(seconds)
    minutes, rest = divmod(total, 60)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"


def _side_cells(side: dict | None) -> list[html.Td]:
    if side is None:
        return [html.Td(NOT_RUN, colSpan=3, style={**_SIDE_CELL, **_MUTED})]
    return [
        html.Td(_percent(side["recall"]), style=_SIDE_CELL),
        html.Td(_percent(side["precision"]), style=_CELL),
        html.Td(format_seconds(side.get("seconds")), style=_CELL),
    ]


def comparison_table(data: dict) -> html.Div:
    """Builds one row per requirement, with recall, precision, and time for each side.

    A side that has not run shows "Not run". Without ground truth, one sentence above the table says so.
    """
    top = html.Tr(
        [html.Th("Requirement", rowSpan=2, style=_CELL)]
        + [html.Th(label, colSpan=3, style=_GROUP_CELL) for _, label in _GROUPS]
    )
    sub = html.Tr(
        [
            html.Th(name, style=_SIDE_CELL if i == 0 else _CELL)
            for _ in _GROUPS
            for i, name in enumerate(("Recall", "Precision", "Time"))
        ]
    )
    rows = [
        html.Tr(
            [html.Td(f"{r['requirement']}  {r['title']}", style=_CELL)]
            + [cell for key, _ in _GROUPS for cell in _side_cells(r[key])]
        )
        for r in data["rows"]
    ]
    parts: list = []
    if not data["has_ground_truth"]:
        parts.append(html.P(NO_GROUND_TRUTH, style=_MUTED))
    parts.append(html.Table([html.Thead([top, sub]), html.Tbody(rows)], id="compare-table"))
    return html.Div(parts)


def render_compare(client: ApiClient, capture_id: int | None, tab: str = "compare"):
    """Renders the table for a capture; returns `(body, alert)`. Does nothing while another tab is open."""
    if tab != "compare":
        return no_update, no_update
    if not capture_id:
        return html.P("Choose a capture to compare.", style=_MUTED), no_update
    return _render(lambda: comparison_table(client.compare(capture_id)))


# Wiring


def layout() -> html.Div:
    return html.Div(
        [
            _field("Capture", dcc.Dropdown(id="compare-capture", options=[], placeholder="Select a capture")),
            html.Div(id="compare-body"),
            html.H3("Approved rules run"),
            html.Button("Run approved rules", id="compare-run", n_clicks=0),
            _field("Run", dcc.Dropdown(id="run-select", options=[], placeholder="Select a run")),
            html.Div(id="results-body"),
            html.Div(
                [
                    html.Button("Export JSON", id="export-json", n_clicks=0),
                    html.Button("Export CSV", id="export-csv", n_clicks=0, style={"marginLeft": "8px"}),
                    dcc.Download(id="download"),
                ],
                style={"margin": "12px 0"},
            ),
        ]
    )


def register(app, client: ApiClient) -> None:
    @app.callback(
        Output("compare-capture", "options"),
        Output("alert", "children", allow_duplicate=True),
        Input("tabs", "value"),
        prevent_initial_call="initial_duplicate",
    )
    def options(tab):
        if tab != "compare":
            return no_update, no_update
        captures, alert = _guarded(client.captures)
        if alert:
            return no_update, alert
        return [{"label": f"{c['id']}: {c['name']}", "value": c["id"]} for c in captures], no_update

    @app.callback(
        Output("compare-body", "children"),
        Output("alert", "children", allow_duplicate=True),
        Input("compare-capture", "value"),
        Input("refresh", "data"),
        Input("tabs", "value"),
        prevent_initial_call="initial_duplicate",
    )
    def body(capture_id, _refresh, tab):
        return render_compare(client, capture_id, tab)
