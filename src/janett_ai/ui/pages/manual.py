"""The Manual review page: pick a requirement and a capture, flag packets, then score the flags against planted faults.

You pick the requirement first, so the packet table shows the fields that matter for it. Once a capture is chosen, the
requirements are its protocol's, and the table's columns are that protocol's fields. The table never hints at which
packets hold a planted fault.
"""

import time

import dash_ag_grid as dag
from dash import ALL, Input, Output, State, ctx, dcc, html, no_update

from janett_ai.core.sections import GRID_SECTIONS
from janett_ai.ui import narrate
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
    capture_protocols,
    error_alert,
    query_int,
    use_case_options,
)
from janett_ai.ui.inspector import PACKET_COLUMN, inspector_panel, packet_column, register_inspector
from janett_ai.ui.pages.ai_views import empty_note, score_blocks
from janett_ai.ui.wizard import HIDDEN, record_review, review_mismatch

DEFAULT_FIELDS = ["index", "src", "pdu_type"]
# The columns an IPv6 capture shows before you choose a requirement.
IPV6_DEFAULT_FIELDS = ["index", "src", "dst", "version"]
NO_SELECTION = "Select one or more packets first."
NO_REQUIREMENT = "Choose a requirement first."
OTHER_PROTOCOL = (
    "{req} is a {req_protocol} requirement, but this capture is {capture_protocol}. Choose another requirement."
)
_PROTOCOL_NAMES = {"dis": "DIS", "ipv6": "IPv6"}
START_FIRST = "Choose a capture and start the review first."
TRUNCATED = "Showing the first 5000 packets."
SUBMITTED = "Review submitted. Your score is below. Select Start review to begin another."
NO_FLAGS = "No flags yet. Select packets in the table, and then select Flag selected."
FLAG_AS_HINT = "A labeled capture scores every IPv6 check, so you can flag a packet under any of them."
_FLAG_AS_BOX = "mt-3 flex flex-wrap items-center gap-2 text-sm"

_DROPDOWN = "jn-dropdown"
_INPUT = (
    "h-9 w-full rounded-lg border border-line bg-bg px-3 text-sm text-fg placeholder:text-muted"
    " focus-visible:outline-2 focus-visible:outline-violet-500"
)


# Pure helpers


def requirement_fields(requirements: list[dict], requirement_id: str | None, protocol: str = "dis") -> list[str]:
    """Returns the fields that matter for a requirement, or `protocol`'s default fields when none is chosen."""
    req = next((r for r in requirements if r["id"] == requirement_id), None)
    if req and req.get("fields"):
        return list(req["fields"])
    return list(IPV6_DEFAULT_FIELDS if protocol == "ipv6" else DEFAULT_FIELDS)


def grid_columns(
    requirements: list[dict], requirement_id: str | None, show_all: bool, protocol: str | None = None
) -> list[dict]:
    """Builds the packet table's column groups, one per protocol section, for the chosen requirement.

    The requirement's protocol picks the columns; before you choose one, `protocol`, the capture's, does. The
    requirement's fields are the visible columns, and a section with none of them hides. With `show_all`, every section
    shows all its fields: the requirement's fields stay in view when a section folds, and the rest show when it opens.
    The header section starts open.
    """
    req = next((r for r in requirements if r["id"] == requirement_id), None)
    protocol = (req or {}).get("protocol") or protocol or "dis"
    chosen = requirement_fields(requirements, requirement_id, protocol)
    groups = []
    for key, title, names in GRID_SECTIONS[protocol]:
        shown = [name for name in names if name in chosen]
        columns = narrate.packet_columns(names if show_all else shown, False, protocol)
        if not columns:
            continue
        columns = [packet_column(c, "manual") if c["field"] == PACKET_COLUMN else c for c in columns]
        if show_all:
            # A folded section always keeps one column, so its header stays in the grid.
            keep = set(shown) or {names[0]}
            for column in columns:
                if column["field"] not in keep:
                    column["columnGroupShow"] = "open"
        groups.append(
            {
                "headerName": title,
                "groupId": key,
                "openByDefault": key == "header",
                "marryChildren": True,
                "children": columns,
            }
        )
    return groups


def selected_packets(rows: list[dict] | None) -> list[int]:
    """Returns the packet indexes of the selected table rows, in order."""
    return sorted(r["index"] for r in rows or [] if isinstance(r, dict) and "index" in r)


def add_flag(
    flags: list[dict], requirement: str | None, selected: list[int] | None, note: str
) -> tuple[list[dict], str | None]:
    """Returns the flags with the selected packets added, and a message when nothing was added."""
    if not selected:
        return flags, NO_SELECTION
    if not requirement:
        return flags, NO_REQUIREMENT
    return [*flags, {"requirement": requirement, "packets": list(selected), "note": note or ""}], None


def flag_requirement(chosen: str | None, flag_as: str | None) -> str | None:
    """Returns the requirement a new flag goes under: the **Flag as** choice on a labeled capture, else the review's."""
    return flag_as or chosen


def flag_as_view(capture_id: int | None, labeled: list[int] | None):
    """Returns `(className, value)` for **Flag as**: shown only for a labeled capture, and cleared otherwise."""
    if capture_id is not None and capture_id in (labeled or []):
        return _FLAG_AS_BOX, no_update
    return HIDDEN, None


def remove_flag(flags: list[dict], position: int) -> list[dict]:
    """Returns the flags without the one at `position`."""
    return [f for i, f in enumerate(flags) if i != position]


def score_view(score: list[dict] | None) -> html.Div:
    """Shows your recall, precision, and false alarms per requirement, each with a plain sentence."""
    if score is None:
        return html.Div(empty_note(narrate.NO_GROUND_TRUTH))
    return score_blocks(score, "you")


def submit(client: ApiClient, session: dict | None, flags: list[dict], now: float):
    """Posts the flags to the session's capture with the elapsed seconds.

    `session` is `{capture_id, start}` from **Start review**. Returns `(score view, alert, session, flags,
    review ID)`. A successful submit clears the session and the flags, so the next review starts fresh, and the
    view says so. On an error, the score view is empty, the session and flags are `no_update`, and the review ID
    is None.
    """
    if not session:
        return html.Div(), error_alert(START_FIRST), no_update, no_update, None
    capture_id, start = session["capture_id"], session["start"]
    review, alert = _guarded(lambda: client.submit_review(capture_id, round(now - start), flags))
    if alert:
        return html.Div(), alert, no_update, no_update, None
    note = html.P(SUBMITTED, className="manual-submitted mb-4 text-sm font-medium text-fg")
    return html.Div([note, score_view(review.get("score"))]), None, None, [], review.get("id")


def guided_submit(body, wizard: dict | None, capture_id: int, review_id: int):
    """Returns `(score view, wizard)` after a submit: a guided check takes the review and moves on.

    A review of another capture than the guided check's doesn't count, and the score view says why.
    """
    why = review_mismatch(wizard, capture_id)
    if why is not None:
        body = html.Div([html.P(why, className="mb-4 text-sm font-medium text-amber-700 dark:text-amber-300"), body])
    return body, record_review(wizard, capture_id, review_id)


def flags_view(flags: list[dict]) -> html.Div:
    """Shows each flag as a chip with its requirement, packets, note, and a remove button."""
    if not flags:
        return html.P(NO_FLAGS, className="text-sm text-muted")
    chips = []
    for i, f in enumerate(flags):
        packets = f["packets"]
        chips.append(
            html.Span(
                [
                    html.Span(
                        f["requirement"], className="font-mono font-semibold text-violet-700 dark:text-violet-300"
                    ),
                    html.Span(
                        f"{'Packet' if len(packets) == 1 else 'Packets'} {', '.join(map(str, packets))}",
                        className="font-mono text-fg",
                    ),
                    *([html.Span(f"“{f['note']}”", className="text-muted")] if f["note"] else []),
                    html.Button(
                        "×",
                        id={"type": "manual-remove", "index": i},
                        n_clicks=0,
                        title="Remove this flag",
                        className="ml-0.5 flex size-5 items-center justify-center rounded-full text-base leading-none"
                        " text-muted hover:bg-raised hover:text-fg",
                        **{"aria-label": f"Remove flag {i + 1}"},
                    ),
                ],
                className="manual-flag inline-flex items-center gap-2 rounded-full border border-violet-500/30"
                " bg-violet-500/5 py-1 pr-1.5 pl-3 text-xs",
            )
        )
    return html.Div(chips, className="flex flex-wrap gap-2")


def selection_text(rows: list[dict] | None) -> str:
    count = len(selected_packets(rows))
    if not count:
        return "No packets selected."
    return f"{count} {'packet' if count == 1 else 'packets'} selected."


def start_review(
    client: ApiClient,
    capture_id: int | None,
    requirement_id: str | None,
    now: float,
    requirements: list[dict] | None = None,
    protocols: dict[str, str] | None = None,
):
    """Loads the packets; returns `(session, rows, truncated_text, alert)`.

    `session` is `{capture_id, start}`, so **Submit review** goes to the loaded capture. A remembered requirement of
    the other protocol than the capture's is refused before any time is spent on it.
    """
    if not requirement_id:
        return no_update, no_update, no_update, error_alert(NO_REQUIREMENT)
    if not capture_id:
        return no_update, no_update, no_update, error_alert("Choose a capture first.")
    req = next((r for r in requirements or [] if r["id"] == requirement_id), None)
    capture_protocol = (protocols or {}).get(str(capture_id))
    if req and capture_protocol and (req.get("protocol") or "dis") != capture_protocol:
        return (
            no_update,
            no_update,
            no_update,
            error_alert(
                OTHER_PROTOCOL.format(
                    req=requirement_id,
                    req_protocol=_PROTOCOL_NAMES[req.get("protocol") or "dis"],
                    capture_protocol=_PROTOCOL_NAMES[capture_protocol],
                )
            ),
        )
    data, alert = _guarded(lambda: client.packets(capture_id))
    if alert:
        return no_update, no_update, no_update, alert
    return {"capture_id": capture_id, "start": now}, data["rows"], TRUNCATED if data["truncated"] else "", None


def resume_review(client: ApiClient, session: dict | None, rows: list[dict] | None, capture_id: int | None = None):
    """Reloads the packets of a review in progress after you come back to the page.

    Returns `(rows, truncated_text, alert, session, flags)`; all `no_update` when no review is in progress or its
    table is loaded. When the capture picker shows another capture, as when the New check wizard opens the page
    for a new choice, the old review is dropped: the session and the flags clear, so nothing scores against a
    capture you no longer see.
    """
    nothing = (no_update,) * 5
    if not session or rows:
        return nothing
    if capture_id is not None and capture_id != session["capture_id"]:
        return [], "", no_update, None, []
    data, alert = _guarded(lambda: client.packets(session["capture_id"]))
    if alert:
        return no_update, no_update, alert, no_update, no_update
    return data["rows"], TRUNCATED if data["truncated"] else "", no_update, no_update, no_update


# Layout


def choices(client: ApiClient) -> tuple[list[dict], list[dict], list, dict[str, str]]:
    """Loads the capture options and the requirements you can review.

    Returns `(captures, requirements, alerts, protocols, labeled)`, where `protocols` maps each capture's ID to its
    protocol and `labeled` lists the IDs of labeled captures.
    """
    captures, capture_alert = _guarded(client.captures)
    requirements, requirement_alert = _guarded(client.requirements)
    return (
        [{"label": f"{c['id']}: {c['name']}", "value": c["id"]} for c in captures or []],
        [r for r in requirements or [] if r["drafting"] == "now"],
        [a for a in (capture_alert, requirement_alert) if a],
        capture_protocols(captures or []),
        [c["id"] for c in captures or [] if c.get("labeled")],
    )


def _labeled(label: str, control) -> html.Div:
    return html.Div([html.Label(label, className=LABEL), control], className="min-w-0")


def _section(title: str, hint: str, body: list, extra=None) -> html.Section:
    header = html.Div(
        [
            html.Div([html.H2(title, className=SECTION_TITLE), html.P(hint, className=SECTION_HINT)]),
            *([extra] if extra is not None else []),
        ],
        className="flex flex-wrap items-start justify-between gap-3",
    )
    return html.Section([header, html.Div(body, className="mt-4")], className=f"{CARD} p-5")


def requirement_text(requirements: list[dict], requirement_id: str | None) -> str:
    req = next((r for r in requirements if r["id"] == requirement_id), None)
    return req["text"] if req else "Choose a requirement to see what to look for. The table shows the fields it needs."


def _grid() -> dag.AgGrid:
    return dag.AgGrid(
        id="manual-grid",
        rowData=[],
        columnDefs=grid_columns([], None, False),
        defaultColDef={
            "sortable": True,
            "filter": True,
            "resizable": True,
            "flex": 1,
            "minWidth": 110,
            "wrapHeaderText": True,
            "autoHeaderHeight": True,
        },
        # AG Grid needs a string row ID; a number logs a console warning on every load.
        getRowId="params.data.index + ''",
        selectedRows=[],
        dashGridOptions={
            "rowSelection": {
                "mode": "multiRow",
                "checkboxes": True,
                "headerCheckbox": True,
                "enableClickSelection": True,
                "enableSelectionWithoutKeys": True,
                "selectAll": "filtered",
            },
            "domLayout": "autoHeight",
            "pagination": True,
            "paginationPageSize": 50,
            "paginationPageSizeSelector": [25, 50, 100, 500],
            "animateRows": False,
            "tooltipShowDelay": 400,
            "localeText": {"noRowsToShow": "Start a review to load the packets."},
        },
        className="jn-grid",
        style={"height": None, "width": "100%"},
    )


def layout(
    capture_options: list[dict] | None = None,
    requirements: list[dict] | None = None,
    capture_id: int | None = None,
    requirement_id: str | None = None,
    protocols: dict[str, str] | None = None,
    labeled: list[int] | None = None,
) -> html.Div:
    """Builds the page. `capture_id` and `requirement_id` preselect the choices, as the New check wizard does.

    `protocols` maps each capture's ID to its protocol, so the requirements follow the chosen capture. `labeled` lists
    the labeled captures, where **Flag as** lets a flag go under any IPv6 requirement.
    """
    requirements = requirements or []
    capture_options = capture_options or []
    protocols = protocols or {}
    # The page fills its choices when it renders: a Dropdown drops a persisted value that isn't in its options,
    # so options that a callback loads later would lose the remembered choice. A preselected value differs from
    # the persisted original, so it wins over the remembered choice.
    if not any(o["value"] == capture_id for o in capture_options):
        capture_id = None
    use_cases = use_case_options(requirements, protocols, capture_id)
    if not any(o["value"] == requirement_id for o in use_cases):
        requirement_id = None
    setup = _section(
        "Choose what to check",
        "Pick the requirement first. The packet table then shows the fields that matter for it.",
        [
            html.Div(
                [
                    _labeled(
                        "Requirement (use case)",
                        dcc.Dropdown(
                            id="manual-requirement",
                            options=use_cases,
                            value=requirement_id,
                            placeholder="Select a requirement",
                            className=_DROPDOWN,
                            persistence=True,
                            persistence_type="session",
                        ),
                    ),
                    _labeled(
                        "Capture",
                        dcc.Dropdown(
                            id="manual-capture",
                            options=capture_options,
                            value=capture_id,
                            placeholder="Select a capture",
                            className=_DROPDOWN,
                            persistence=True,
                            persistence_type="session",
                        ),
                    ),
                    html.Div(
                        html.Button("Start review", id="manual-start", n_clicks=0, className=BUTTON_PRIMARY),
                        className="flex items-end",
                    ),
                ],
                className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto]",
            ),
            html.P(
                requirement_text(requirements, requirement_id),
                id="manual-requirement-text",
                className="mt-3 text-sm text-fg",
            ),
        ],
    )
    show_all = dcc.Checklist(
        id="manual-show-all",
        options=[{"label": " Show all fields", "value": "all"}],
        value=[],
        className="jn-switch text-sm text-fg",
    )
    packets = _section(
        "Packets",
        "Select the packets that break the requirement: click a row, or use its checkbox."
        " Select a packet number to inspect the packet section by section.",
        [
            html.P(id="manual-truncated", className="mb-2 text-xs text-muted"),
            _grid(),
            html.Div(
                [
                    html.P("No packets selected.", id="manual-selection", className="text-sm text-muted"),
                    html.Div(
                        [
                            dcc.Input(
                                id="manual-note", type="text", value="", placeholder="Note (optional)", className=_INPUT
                            ),
                            html.Button(
                                "Flag selected",
                                id="manual-flag",
                                n_clicks=0,
                                className=BUTTON_PRIMARY + " shrink-0",
                            ),
                        ],
                        className="flex w-full max-w-md items-center gap-2",
                    ),
                ],
                className="mt-4 flex flex-wrap items-center justify-between gap-3",
            ),
            html.Div(
                [
                    html.Label("Flag as", htmlFor="manual-flag-as", className=LABEL + " mb-0"),
                    html.Div(
                        dcc.Dropdown(
                            id="manual-flag-as",
                            options=[
                                {"label": f"{r['id']}  {r['title']}", "value": r["id"]}
                                for r in requirements
                                if r.get("protocol") == "ipv6"
                            ],
                            value=None,
                            placeholder="The requirement you chose",
                            className=_DROPDOWN,
                        ),
                        className="w-72 max-w-full",
                    ),
                    html.Span(FLAG_AS_HINT, className="text-xs text-muted"),
                ],
                id="manual-flag-as-box",
                className=flag_as_view(capture_id, labeled)[0],
            ),
            html.P(id="manual-message", className="mt-2 text-sm text-amber-700 dark:text-amber-300"),
        ],
        extra=show_all,
    )
    flags = _section(
        "Your flags",
        "Each flag names a requirement and the packets you think break it.",
        [
            html.Div(id="manual-flags-list"),
            html.Div(
                html.Button("Submit review", id="manual-submit", n_clicks=0, className=BUTTON),
                className="mt-4 border-t border-line pt-4",
            ),
            html.Div(id="manual-score", className="mt-4"),
        ],
    )
    return html.Div(
        [
            html.Div(
                [
                    html.H1("Manual review", className="text-2xl font-semibold tracking-tight text-fg"),
                    html.P(
                        "Inspect the packets yourself and flag the faults you find."
                        " When you submit, your flags are scored against the planted faults.",
                        className="mt-1 max-w-2xl text-sm text-muted",
                    ),
                ]
            ),
            setup,
            packets,
            flags,
            # Session storage keeps a review in progress when you open another page and come back.
            dcc.Store(id="manual-start-time", storage_type="session"),  # {capture_id, start} of the loaded review
            dcc.Store(id="manual-flags", data=[], storage_type="session"),
            dcc.Store(id="manual-requirements", data=requirements),
            dcc.Store(id="manual-capture-protocols", data=protocols),
            dcc.Store(id="manual-labeled-captures", data=labeled or []),
            inspector_panel("manual"),
        ],
        className="flex flex-col gap-6",
    )


def page_layout(client: ApiClient, capture: str | None = None, usecase: str | None = None, **_query) -> html.Div:
    """Builds the page; `capture` and `usecase` from the query string preselect the choices."""
    captures, requirements, alerts, protocols, labeled = choices(client)
    return html.Div([*alerts, layout(captures, requirements, query_int(capture), usecase, protocols, labeled)])


# Wiring


def register(app, client: ApiClient) -> None:
    register_inspector(app, client, "manual", session_store="manual-start-time")

    @app.callback(
        Output("manual-start-time", "data"),
        Output("manual-grid", "rowData"),
        Output("manual-grid", "selectedRows"),
        Output("manual-truncated", "children"),
        Output("manual-flags", "data", allow_duplicate=True),
        Output("manual-score", "children", allow_duplicate=True),
        Output("alert", "children", allow_duplicate=True),
        Input("manual-start", "n_clicks"),
        State("manual-capture", "value"),
        State("manual-requirement", "value"),
        State("manual-requirements", "data"),
        State("manual-capture-protocols", "data"),
        prevent_initial_call=True,
    )
    def start(_clicks, capture_id, requirement_id, requirements, protocols):
        if not _clicked():
            return (no_update,) * 7
        session, rows, text, alert = start_review(
            client, capture_id, requirement_id, time.time(), requirements, protocols
        )
        if alert:
            return (no_update,) * 6 + (alert,)
        return session, rows, [], text, [], "", None

    @app.callback(
        Output("manual-grid", "rowData", allow_duplicate=True),
        Output("manual-truncated", "children", allow_duplicate=True),
        Output("alert", "children", allow_duplicate=True),
        Output("manual-start-time", "data", allow_duplicate=True),
        Output("manual-flags", "data", allow_duplicate=True),
        # The session store fills itself after the page mounts, so its data is the trigger.
        Input("manual-start-time", "data"),
        State("manual-grid", "rowData"),
        State("manual-capture", "value"),
        prevent_initial_call="initial_duplicate",
    )
    def resume(session, rows, capture_id):
        return resume_review(client, session, rows, capture_id)

    @app.callback(
        Output("manual-requirement", "options"),
        # Fires when the page mounts too, after the capture picker takes back its remembered choice.
        Input("manual-capture", "value"),
        State("manual-requirements", "data"),
        State("manual-capture-protocols", "data"),
    )
    def use_cases(capture_id, requirements, protocols):
        return use_case_options(requirements or [], protocols, capture_id)

    @app.callback(
        Output("manual-grid", "columnDefs"),
        Output("manual-requirement-text", "children"),
        Input("manual-requirement", "value"),
        Input("manual-show-all", "value"),
        Input("manual-capture", "value"),
        State("manual-requirements", "data"),
        State("manual-capture-protocols", "data"),
    )
    def columns(requirement_id, show_all, capture_id, requirements, protocols):
        requirements = requirements or []
        protocol = (protocols or {}).get(str(capture_id))
        return grid_columns(requirements, requirement_id, bool(show_all), protocol), requirement_text(
            requirements, requirement_id
        )

    @app.callback(
        Output("manual-flag-as-box", "className"),
        Output("manual-flag-as", "value"),
        Input("manual-capture", "value"),
        State("manual-labeled-captures", "data"),
    )
    def flag_as(capture_id, labeled):
        return flag_as_view(capture_id, labeled)

    @app.callback(Output("manual-selection", "children"), Input("manual-grid", "selectedRows"))
    def selection(rows):
        return selection_text(rows)

    @app.callback(
        Output("manual-flags", "data"),
        Output("manual-message", "children"),
        Output("manual-grid", "selectedRows", allow_duplicate=True),
        Output("manual-note", "value"),
        Input("manual-flag", "n_clicks"),
        Input({"type": "manual-remove", "index": ALL}, "n_clicks"),
        State("manual-flags", "data"),
        State("manual-requirement", "value"),
        State("manual-flag-as", "value"),
        State("manual-note", "value"),
        State("manual-grid", "selectedRows"),
        prevent_initial_call=True,
    )
    def change_flags(_flag, _removes, flags, requirement, flag_as, note, rows):
        if not _clicked():
            return no_update, no_update, no_update, no_update
        flags = flags or []
        if ctx.triggered_id == "manual-flag":
            new, message = add_flag(flags, flag_requirement(requirement, flag_as), selected_packets(rows), note or "")
            if message:
                return new, message, no_update, no_update
            # A new flag clears the selection and the note, so the next flag starts from nothing.
            return new, "", [], ""
        return remove_flag(flags, ctx.triggered_id["index"]), "", no_update, no_update

    @app.callback(Output("manual-flags-list", "children"), Input("manual-flags", "data"))
    def show_flags(flags):
        return flags_view(flags or [])

    @app.callback(
        Output("manual-score", "children"),
        Output("alert", "children", allow_duplicate=True),
        Output("manual-start-time", "data", allow_duplicate=True),
        Output("manual-flags", "data", allow_duplicate=True),
        Output("manual-grid", "rowData", allow_duplicate=True),
        Output("manual-grid", "selectedRows", allow_duplicate=True),
        Output("manual-truncated", "children", allow_duplicate=True),
        Output("wizard", "data", allow_duplicate=True),
        Input("manual-submit", "n_clicks"),
        State("manual-start-time", "data"),
        State("manual-flags", "data"),
        State("wizard", "data"),
        prevent_initial_call=True,
    )
    def submit_review(_clicks, session, flags, wizard):
        if not _clicked():
            return (no_update,) * 8
        body, alert, new_session, new_flags, review_id = submit(client, session, flags or [], time.time())
        if alert:
            return no_update, alert, no_update, no_update, no_update, no_update, no_update, no_update
        # The review is over: empty the table, so the page no longer looks mid-review. A guided check moves on.
        body, guided = guided_submit(body, wizard, session["capture_id"], review_id)
        return body, None, new_session, new_flags, [], [], "", guided
