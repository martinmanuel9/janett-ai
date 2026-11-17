"""The Manual review screen: flag packets by requirement, then score the flags against planted faults."""

import time

from dash import ALL, Input, Output, State, ctx, dash_table, dcc, html, no_update

from janett_ai.core.records import FIELDS
from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import _CELL, _MUTED, _clicked, _field, _guarded, error_alert

COLUMNS = [
    "index",
    "src",
    "pdu_type",
    "protocol_version",
    "exercise_id",
    "protocol_family",
    "expected_family",
    "length",
    "datagram_length",
    "status_tei",
    "status_lvc",
    "status_cei",
    "entity_site",
    "entity_app",
    "entity_number",
]
NO_SELECTION = "Select one or more packets first."
NO_REQUIREMENT = "Choose a requirement first."
NO_GROUND_TRUTH = "This capture has no planted faults, so there's nothing to score against."
START_FIRST = "Choose a capture and start the review first."
TRUNCATED = "Showing the first 5000 packets"


# Pure helpers


def table_columns() -> list[dict]:
    """Builds the packet table's columns; integer fields are numeric so a bare number filters by equality."""
    return [{"name": c, "id": c, **({"type": "numeric"} if FIELDS[c].type == "int" else {})} for c in COLUMNS]


def add_flag(
    flags: list[dict], requirement: str | None, selected: list[int] | None, note: str
) -> tuple[list[dict], str | None]:
    """Returns the flags with the selected packets added, and a message when nothing was added."""
    if not selected:
        return flags, NO_SELECTION
    if not requirement:
        return flags, NO_REQUIREMENT
    return [*flags, {"requirement": requirement, "packets": list(selected), "note": note or ""}], None


def remove_flag(flags: list[dict], position: int) -> list[dict]:
    """Returns the flags without the one at `position`."""
    return [f for i, f in enumerate(flags) if i != position]


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{round(value * 100)} %"


def score_table(score: list[dict] | None, table_id: str = "manual-score-table") -> html.Div:
    """Shows each requirement's planted, detected, and false-alarm counts, with precision and recall."""
    if score is None:
        return html.Div(html.P(NO_GROUND_TRUTH, style=_MUTED))
    rows = [
        {
            "requirement": s["requirement"],
            "planted": s["planted"],
            "detected": s["detected"],
            "false_alarms": s["false_alarms"],
            "precision": _percent(s.get("precision")),
            "recall": _percent(s.get("recall")),
        }
        for s in score
    ]
    columns = [
        {"name": "Requirement", "id": "requirement"},
        {"name": "Planted", "id": "planted"},
        {"name": "Detected", "id": "detected"},
        {"name": "False alarms", "id": "false_alarms"},
        {"name": "Precision", "id": "precision"},
        {"name": "Recall", "id": "recall"},
    ]
    return html.Div(dash_table.DataTable(id=table_id, columns=columns, data=rows, style_cell=_CELL))


def submit(client: ApiClient, session: dict | None, flags: list[dict], now: float) -> tuple[html.Div, html.Div | None]:
    """Posts the flags to the session's capture with the elapsed seconds.

    `session` is `{capture_id, start}` from **Start review**. Returns the score
    view, or an empty view and an alert.
    """
    if not session:
        return html.Div(), error_alert(START_FIRST)
    capture_id, start = session["capture_id"], session["start"]
    review, alert = _guarded(lambda: client.submit_review(capture_id, round(now - start), flags))
    if alert:
        return html.Div(), alert
    return score_table(review.get("score")), None


def flags_view(flags: list[dict]) -> html.Div:
    if not flags:
        return html.P("No flags yet.", style=_MUTED)
    items = [
        html.Li(
            [
                html.Span(f"{f['requirement']}: packets {', '.join(map(str, f['packets']))}"),
                html.Span(f" ({f['note']})" if f["note"] else "", style=_MUTED),
                html.Button(
                    "Remove", id={"type": "manual-remove", "index": i}, n_clicks=0, style={"marginLeft": "12px"}
                ),
            ]
        )
        for i, f in enumerate(flags)
    ]
    return html.Ul(items)


def start_review(client: ApiClient, capture_id: int | None, now: float):
    """Loads the packets; returns `(session, rows, truncated_text, alert)`.

    `session` is `{capture_id, start}`, so **Submit review** goes to the loaded capture.
    """
    if not capture_id:
        return no_update, no_update, no_update, error_alert("Choose a capture first.")
    data, alert = _guarded(lambda: client.packets(capture_id))
    if alert:
        return no_update, no_update, no_update, alert
    rows = [{**r, "id": r["index"]} for r in data["rows"]]
    return {"capture_id": capture_id, "start": now}, rows, TRUNCATED if data["truncated"] else "", None


def resume_review(client: ApiClient, session: dict | None, rows: list[dict] | None):
    """Reloads the packets of a review in progress after you come back to the page.

    Returns `(rows, truncated_text, alert)`; all `no_update` when no review is in progress or its table is loaded.
    """
    if not session or rows:
        return no_update, no_update, no_update
    data, alert = _guarded(lambda: client.packets(session["capture_id"]))
    if alert:
        return no_update, no_update, alert
    return [{**r, "id": r["index"]} for r in data["rows"]], TRUNCATED if data["truncated"] else "", no_update


# Wiring


def choices(client: ApiClient) -> tuple[list[dict], list[dict], list]:
    """Loads the capture and requirement choices; returns `(captures, requirements, alerts)`."""
    captures, capture_alert = _guarded(client.captures)
    requirements, requirement_alert = _guarded(client.requirements)
    return (
        [{"label": f"{c['id']}: {c['name']}", "value": c["id"]} for c in captures or []],
        [{"label": f"{r['id']}  {r['title']}", "value": r["id"]} for r in requirements or [] if r["drafting"] == "now"],
        [a for a in (capture_alert, requirement_alert) if a],
    )


def layout(capture_options: list[dict] | None = None, requirement_options: list[dict] | None = None) -> html.Div:
    # The page fills its choices when it renders: a Dropdown drops a persisted value that isn't in its options,
    # so options that a callback loads later would lose the remembered capture.
    return html.Div(
        [
            _field(
                "Capture",
                dcc.Dropdown(
                    id="manual-capture",
                    options=capture_options or [],
                    placeholder="Select a capture",
                    persistence=True,
                    persistence_type="session",
                ),
            ),
            html.Button("Start review", id="manual-start", n_clicks=0),
            # Session storage keeps a review in progress when you open another page and come back.
            dcc.Store(id="manual-start-time", storage_type="session"),  # {capture_id, start} of the loaded review
            dcc.Store(id="manual-flags", data=[], storage_type="session"),
            html.P(id="manual-truncated", style=_MUTED),
            dash_table.DataTable(
                id="manual-table",
                columns=table_columns(),
                data=[],
                filter_action="native",
                sort_action="native",
                row_selectable="multi",
                selected_rows=[],
                page_size=25,
                style_cell=_CELL,
            ),
            _field(
                "Requirement",
                dcc.Dropdown(
                    id="manual-requirement", options=requirement_options or [], placeholder="Select a requirement"
                ),
            ),
            _field("Note", dcc.Input(id="manual-note", type="text", value="", style={"width": "100%"})),
            html.Button("Flag selected", id="manual-flag", n_clicks=0),
            html.P(id="manual-message", style=_MUTED),
            html.H4("Flags"),
            html.Div(id="manual-flags-list"),
            html.Button("Submit review", id="manual-submit", n_clicks=0),
            html.Div(id="manual-score"),
        ]
    )


def register(app, client: ApiClient) -> None:
    @app.callback(
        Output("manual-start-time", "data"),
        Output("manual-table", "data"),
        Output("manual-table", "selected_rows"),
        Output("manual-truncated", "children"),
        Output("manual-flags", "data", allow_duplicate=True),
        Output("manual-score", "children", allow_duplicate=True),
        Output("alert", "children", allow_duplicate=True),
        Input("manual-start", "n_clicks"),
        State("manual-capture", "value"),
        prevent_initial_call=True,
    )
    def start(_clicks, capture_id):
        if not _clicked():
            return (no_update,) * 7
        session, rows, text, alert = start_review(client, capture_id, time.time())
        if alert:
            return (no_update,) * 6 + (alert,)
        return session, rows, [], text, [], "", None

    @app.callback(
        Output("manual-table", "data", allow_duplicate=True),
        Output("manual-truncated", "children", allow_duplicate=True),
        Output("alert", "children", allow_duplicate=True),
        # The session store fills itself after the page mounts, so its data is the trigger.
        Input("manual-start-time", "data"),
        State("manual-table", "data"),
        prevent_initial_call="initial_duplicate",
    )
    def resume(session, rows):
        return resume_review(client, session, rows)

    @app.callback(
        Output("manual-flags", "data"),
        Output("manual-message", "children"),
        Input("manual-flag", "n_clicks"),
        Input({"type": "manual-remove", "index": ALL}, "n_clicks"),
        State("manual-flags", "data"),
        State("manual-requirement", "value"),
        State("manual-note", "value"),
        State("manual-table", "selected_row_ids"),
        prevent_initial_call=True,
    )
    def change_flags(_flag, _removes, flags, requirement, note, selected):
        if not _clicked():
            return no_update, no_update
        flags = flags or []
        if ctx.triggered_id == "manual-flag":
            new, message = add_flag(flags, requirement, selected, note or "")
            return new, message or ""
        return remove_flag(flags, ctx.triggered_id["index"]), ""

    @app.callback(Output("manual-flags-list", "children"), Input("manual-flags", "data"))
    def show_flags(flags):
        return flags_view(flags or [])

    @app.callback(
        Output("manual-score", "children"),
        Output("alert", "children", allow_duplicate=True),
        Input("manual-submit", "n_clicks"),
        State("manual-start-time", "data"),
        State("manual-flags", "data"),
        prevent_initial_call=True,
    )
    def submit_review(_clicks, session, flags):
        if not _clicked():
            return no_update, no_update
        body, alert = submit(client, session, flags or [], time.time())
        return (no_update, alert) if alert else (body, None)
