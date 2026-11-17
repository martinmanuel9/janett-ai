"""The Compare screen: manual review, AI agent, and approved rules side by side, per requirement."""

from dash import Input, Output, dcc, html, no_update

from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import _CELL, _MUTED, _field, _guarded, _render
from janett_ai.ui.narrate import format_seconds
from janett_ai.ui.pages.manual import NO_GROUND_TRUTH

NOT_RUN = "Not run"
_GROUPS = [("manual", "Manual"), ("ai", "AI agent"), ("rules", "Approved rules")]
_GROUP_CELL = {**_CELL, "textAlign": "center", "borderLeft": "1px solid #ccc"}
_SIDE_CELL = {**_CELL, "borderLeft": "1px solid #ccc"}


# Pure helpers


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{round(value * 100)} %"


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


def render_compare(client: ApiClient, capture_id: int | None):
    """Renders the table for a capture; returns `(body, alert)`."""
    if not capture_id:
        return html.P("Choose a capture to compare.", style=_MUTED), no_update
    return _render(lambda: comparison_table(client.compare(capture_id)))


# Wiring


def choices(client: ApiClient) -> tuple[list[dict], list]:
    """Loads the capture choices; returns `(options, alerts)`."""
    captures, alert = _guarded(client.captures)
    return [{"label": f"{c['id']}: {c['name']}", "value": c["id"]} for c in captures or []], [alert] if alert else []


def layout(capture_options: list[dict] | None = None, capture_id: int | None = None) -> html.Div:
    # The page fills its choices when it renders: a Dropdown drops a persisted value that isn't in its options,
    # so options that a callback loads later would lose the remembered capture. A `capture_id` from the query
    # string differs from the persisted original, so it wins over the remembered choice.
    return html.Div(
        [
            _field(
                "Capture",
                dcc.Dropdown(
                    id="compare-capture",
                    options=capture_options or [],
                    value=capture_id if any(o["value"] == capture_id for o in capture_options or []) else None,
                    placeholder="Select a capture",
                    persistence=True,
                    persistence_type="session",
                ),
            ),
            dcc.Store(id="compare-refresh", data=0),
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
        Output("compare-body", "children"),
        Output("alert", "children", allow_duplicate=True),
        Input("compare-capture", "value"),
        Input("compare-refresh", "data"),
        prevent_initial_call="initial_duplicate",
    )
    def body(capture_id, _refresh):
        return render_compare(client, capture_id)
