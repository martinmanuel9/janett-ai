"""The Manual review page: pick a requirement and a capture, mark packets pass or fail, then score the verdicts against planted faults.

You pick the requirement first, so the packet table shows the fields that matter for it. Once a capture is chosen, the
requirements are its protocol's, and the table's columns are that protocol's fields. The table never hints at which
packets hold a planted fault.
"""

import time

import dash_ag_grid as dag
from dash import ALL, Input, Output, State, ctx, dcc, html, no_update

from janett_ai.core.manual import NO_REASON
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
from janett_ai.ui.inspector import (
    PACKET_COLUMN,
    field_pick_type,
    inspector_panel,
    packet_column,
    register_inspector,
)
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
NO_VERDICTS = "No verdicts yet. Select packets in the table, and then select Pass or Fail."
NO_FAIL_REASON = "Add a reason for the fail."
FLAG_AS_HINT = "A labeled capture scores every IPv6 check, so you can mark a packet under any of them."
VERDICT_LABELS = {"pass": "Pass", "fail": "Fail"}
VERDICT_COLUMN = {"headerName": "Verdict", "field": "verdict", "minWidth": 90, "maxWidth": 110, "flex": 0}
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


def normalize_verdicts(verdicts: list[dict] | None) -> list[dict]:
    """Returns the stored verdicts in the current shape.

    A browser can hold a review from before verdicts: its entries have a `note` and no `verdict`. They read as fails,
    with the note as the reason, or "No reason recorded" when it's empty.
    """
    out = []
    for v in verdicts or []:
        if not isinstance(v, dict) or not v.get("packets"):
            continue
        verdict = v.get("verdict") if v.get("verdict") in VERDICT_LABELS else "fail"
        reason = (v.get("reason") if "reason" in v else v.get("note")) or ""
        reason = reason.strip() or (NO_REASON if verdict == "fail" else "")
        out.append(
            {
                "requirement": v.get("requirement"),
                "packets": list(v["packets"]),
                "verdict": verdict,
                "reason": reason,
                "field": v.get("field") or None,
            }
        )
    return out


def fail_disabled(reason: str | None) -> bool:
    """Returns whether **Fail** is disabled: it needs a reason with text in it."""
    return not (reason or "").strip()


def add_verdict(
    verdicts: list[dict],
    requirement: str | None,
    selected: list[int] | None,
    verdict: str,
    reason: str | None,
    field: str | None = None,
) -> tuple[list[dict], str | None]:
    """Returns the verdicts with the selected packets added, and a message when nothing was added.

    A fail needs a reason. A packet takes one verdict for each requirement, so a packet that has one already is refused.
    """
    if not selected:
        return verdicts, NO_SELECTION
    if not requirement:
        return verdicts, NO_REQUIREMENT
    reason = (reason or "").strip()
    if verdict == "fail" and not reason:
        return verdicts, NO_FAIL_REASON
    taken = sorted({p for v in verdicts if v.get("requirement") == requirement for p in v["packets"]} & set(selected))
    if taken:
        shown = ", ".join(map(str, taken))
        return (
            verdicts,
            f"{'Packet' if len(taken) == 1 else 'Packets'} {shown} already marked for {requirement}. Remove it first.",
        )
    entry = {
        "requirement": requirement,
        "packets": list(selected),
        "verdict": verdict,
        "reason": reason,
        "field": field or None,
    }
    return [*verdicts, entry], None


def set_verdict(
    verdicts: list[dict],
    requirement: str | None,
    packet: int | None,
    verdict: str,
    reason: str | None,
    field: str | None = None,
) -> tuple[list[dict], str | None]:
    """Returns the verdicts with `packet`'s verdict for `requirement` replaced, and a message when nothing changed.

    The popup's **Pass** and **Fail** use it (D81): the packet leaves any verdict it had for the requirement, and a
    verdict left with no packets goes. A fail needs a reason.
    """
    if packet is None:
        return verdicts, NO_SELECTION
    if not requirement:
        return verdicts, NO_REQUIREMENT
    reason = (reason or "").strip()
    if verdict == "fail" and not reason:
        return verdicts, NO_FAIL_REASON
    kept = clear_verdict(verdicts, requirement, packet)
    entry = {
        "requirement": requirement,
        "packets": [packet],
        "verdict": verdict,
        "reason": reason,
        "field": field or None,
    }
    return [*kept, entry], None


def clear_verdict(verdicts: list[dict], requirement: str | None, packet: int | None) -> list[dict]:
    """Returns the verdicts with `packet` taken out of each verdict for `requirement`; a verdict left empty goes."""
    kept = []
    for v in verdicts:
        if v.get("requirement") == requirement and packet in v["packets"]:
            rest = [p for p in v["packets"] if p != packet]
            if rest:
                kept.append({**v, "packets": rest})
            continue
        kept.append(v)
    return kept


def packet_verdict(verdicts: list[dict] | None, requirement: str | None, packet: int | None) -> dict | None:
    """Returns the verdict `packet` has for `requirement`, or None when it has none."""
    for v in normalize_verdicts(verdicts):
        if v["requirement"] == requirement and packet in v["packets"]:
            return v
    return None


def current_view(verdict: dict | None, requirement: str | None) -> tuple[html.P, str]:
    """Returns the popup's line for the open packet's verdict for the requirement, and the **Remove** button's class.

    **Remove** shows only when the packet has a verdict.
    """
    if not requirement:
        return html.P(NO_REQUIREMENT, className="text-sm text-muted"), HIDDEN
    if verdict is None:
        return html.P(f"Not reviewed for {requirement}.", className="manual-pop-none text-sm text-muted"), HIDDEN
    parts = [
        html.Span(VERDICT_LABELS[verdict["verdict"]], className="font-semibold text-fg"),
        html.Span(f" for {requirement}", className="text-muted"),
    ]
    if verdict.get("field"):
        parts.append(html.Span(f", field {verdict['field']}", className="text-muted"))
    if verdict.get("reason"):
        parts.append(html.Span(f": {verdict['reason']}", className="text-fg"))
    return html.P(parts, className="manual-pop-verdict min-w-0 text-sm"), BUTTON + " shrink-0"


def verdict_requirement(chosen: str | None, flag_as: str | None) -> str | None:
    """Returns the requirement a new verdict goes under: the **Mark as** choice on a labeled capture, else the review's."""
    return flag_as or chosen


def verdict_as_view(capture_id: int | None, labeled: list[int] | None):
    """Returns `(className, value)` for **Mark as**: shown only for a labeled capture, and cleared otherwise."""
    if capture_id is not None and capture_id in (labeled or []):
        return _FLAG_AS_BOX, no_update
    return HIDDEN, None


def remove_verdict(verdicts: list[dict], position: int) -> list[dict]:
    """Returns the verdicts without the one at `position`."""
    return [v for i, v in enumerate(verdicts) if i != position]


def field_options(requirements: list[dict], requirement_id: str | None) -> list[str]:
    """Returns the fields of a requirement, for the **Field** picker; none before you choose one."""
    req = next((r for r in requirements if r["id"] == requirement_id), None)
    return list((req or {}).get("fields") or [])


def rows_with_verdicts(rows: list[dict] | None, verdicts: list[dict] | None, requirement: str | None) -> list[dict]:
    """Returns the packet rows with a `verdict` of "Pass", "Fail", or "" for the requirement in view."""
    marks = {
        p: VERDICT_LABELS[v["verdict"]]
        for v in normalize_verdicts(verdicts)
        if v["requirement"] == requirement
        for p in v["packets"]
    }
    return [{**r, "verdict": marks.get(r.get("index"), "")} for r in rows or []]


def score_view(score: list[dict] | None) -> html.Div:
    """Shows your recall, precision, and false alarms per requirement, each with a plain sentence."""
    if score is None:
        return html.Div(empty_note(narrate.NO_GROUND_TRUTH))
    return score_blocks(score, "you")


def submit(client: ApiClient, session: dict | None, verdicts: list[dict], now: float):
    """Posts the verdicts to the session's capture with the elapsed seconds.

    `session` is `{capture_id, start}` from **Start review**. Returns `(score view, alert, session, verdicts,
    review ID)`. A successful submit clears the session and the verdicts, so the next review starts fresh, and the
    view says so. On an error, the score view is empty, the session and verdicts are `no_update`, and the review ID
    is None.
    """
    if not session:
        return html.Div(), error_alert(START_FIRST), no_update, no_update, None
    capture_id, start = session["capture_id"], session["start"]
    review, alert = _guarded(lambda: client.submit_review(capture_id, round(now - start), normalize_verdicts(verdicts)))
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


def verdicts_view(verdicts: list[dict]) -> html.Div:
    """Shows each verdict as a chip with its verdict, requirement, packets, field, reason, and a remove button."""
    verdicts = normalize_verdicts(verdicts)
    if not verdicts:
        return html.P(NO_VERDICTS, className="text-sm text-muted")
    chips = []
    for i, v in enumerate(verdicts):
        packets = v["packets"]
        passed = v["verdict"] == "pass"
        chips.append(
            html.Span(
                [
                    html.Span(
                        VERDICT_LABELS[v["verdict"]],
                        className="font-semibold "
                        + ("text-emerald-700 dark:text-emerald-300" if passed else "text-rose-700 dark:text-rose-300"),
                    ),
                    html.Span(
                        v["requirement"], className="font-mono font-semibold text-violet-700 dark:text-violet-300"
                    ),
                    html.Span(
                        f"{'Packet' if len(packets) == 1 else 'Packets'} {', '.join(map(str, packets))}",
                        className="font-mono text-fg",
                    ),
                    *([html.Span(f"Field {v['field']}", className="font-mono text-muted")] if v["field"] else []),
                    *([html.Span(f"“{v['reason']}”", className="text-muted")] if v["reason"] else []),
                    html.Button(
                        "×",
                        id={"type": "manual-remove", "index": i},
                        n_clicks=0,
                        title="Remove this verdict",
                        className="ml-0.5 flex size-5 items-center justify-center rounded-full text-base leading-none"
                        " text-muted hover:bg-raised hover:text-fg",
                        **{"aria-label": f"Remove verdict {i + 1}"},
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

    Returns `(rows, truncated_text, alert, session, verdicts)`; all `no_update` when no review is in progress or its
    table is loaded. When the capture picker shows another capture, as when the New check wizard opens the page
    for a new choice, the old review is dropped: the session and the verdicts clear, so nothing scores against a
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


def with_verdict_column(groups: list[dict]) -> list[dict]:
    """Puts the **Verdict** column in front of the packet table's column groups."""
    return [dict(VERDICT_COLUMN), *groups]


def _grid() -> dag.AgGrid:
    return dag.AgGrid(
        id="manual-grid",
        rowData=[],
        columnDefs=with_verdict_column(grid_columns([], None, False)),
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
                # A row click opens the packet popup; only the checkbox selects (D81).
                "enableClickSelection": False,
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
    the labeled captures, where **Mark as** lets a verdict go under any IPv6 requirement.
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
        "Select a row to review its packet in a popup, with Pass and Fail beside it."
        " To mark several packets at once, select their checkboxes, then select Pass or Fail below the table.",
        [
            html.P(id="manual-truncated", className="mb-2 text-xs text-muted"),
            _grid(),
            html.Div(
                [
                    html.P("No packets selected.", id="manual-selection", className="text-sm text-muted"),
                    html.Div(
                        [
                            dcc.Input(
                                id="manual-note",
                                type="text",
                                value="",
                                placeholder="Reason (required for a fail)",
                                className=_INPUT,
                            ),
                            html.Div(
                                dcc.Dropdown(
                                    id="manual-field",
                                    options=[],
                                    value=None,
                                    placeholder="Field (optional)",
                                    className=_DROPDOWN,
                                ),
                                className="w-48 shrink-0",
                            ),
                            html.Button("Pass", id="manual-pass", n_clicks=0, className=BUTTON + " shrink-0"),
                            html.Button(
                                "Fail",
                                id="manual-fail",
                                n_clicks=0,
                                disabled=True,
                                className=BUTTON_PRIMARY + " shrink-0 disabled:opacity-50",
                            ),
                        ],
                        className="flex w-full max-w-2xl items-center gap-2",
                    ),
                ],
                className="mt-4 flex flex-wrap items-center justify-between gap-3",
            ),
            html.Div(
                [
                    html.Label("Mark as", htmlFor="manual-flag-as", className=LABEL + " mb-0"),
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
                className=verdict_as_view(capture_id, labeled)[0],
            ),
            html.P(id="manual-message", className="mt-2 text-sm text-amber-700 dark:text-amber-300"),
        ],
        extra=show_all,
    )
    verdicts = _section(
        "Your verdicts",
        "Each verdict names a requirement and the packets you passed or failed. A packet you don't mark stays not reviewed.",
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
                        "Inspect the packets yourself and mark each one Pass or Fail, with a reason for every fail."
                        " When you submit, your verdicts are scored against the planted faults.",
                        className="mt-1 max-w-2xl text-sm text-muted",
                    ),
                ]
            ),
            setup,
            packets,
            verdicts,
            # Session storage keeps a review in progress when you open another page and come back.
            dcc.Store(id="manual-start-time", storage_type="session"),  # {capture_id, start} of the loaded review
            dcc.Store(id="manual-flags", data=[], storage_type="session"),
            dcc.Store(id="manual-requirements", data=requirements),
            dcc.Store(id="manual-capture-protocols", data=protocols),
            dcc.Store(id="manual-labeled-captures", data=labeled or []),
            inspector_panel("manual", footer=popup_footer(requirements), navigable=True),
        ],
        className="flex flex-col gap-6",
    )


def popup_footer(requirements: list[dict]) -> html.Div:
    """Lays out the verdict inputs pinned under the packet in the popup (D81)."""
    return html.Div(
        [
            html.Div(
                [
                    html.Div(id="manual-pop-current", className="min-w-0"),
                    html.Button("Remove", id="manual-pop-remove", n_clicks=0, className=HIDDEN),
                ],
                className="flex items-center justify-between gap-3",
            ),
            html.Div(
                [
                    html.Label("Mark as", htmlFor="manual-pop-flag-as", className=LABEL + " mb-0"),
                    html.Div(
                        dcc.Dropdown(
                            id="manual-pop-flag-as",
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
                ],
                id="manual-pop-flag-as-box",
                className=HIDDEN,
            ),
            html.Div(
                [
                    dcc.Input(
                        id="manual-pop-reason",
                        type="text",
                        value="",
                        placeholder="Reason (required for a fail)",
                        className=_INPUT,
                    ),
                    html.Div(
                        dcc.Dropdown(
                            id="manual-pop-field",
                            options=[],
                            value=None,
                            placeholder="Field (optional)",
                            className=_DROPDOWN,
                        ),
                        className="w-full sm:w-48 sm:shrink-0",
                    ),
                    html.Div(
                        [
                            html.Button("Pass", id="manual-pop-pass", n_clicks=0, className=BUTTON),
                            html.Button(
                                "Fail",
                                id="manual-pop-fail",
                                n_clicks=0,
                                disabled=True,
                                className=BUTTON_PRIMARY + " disabled:opacity-50",
                            ),
                        ],
                        className="flex shrink-0 gap-2",
                    ),
                ],
                className="flex flex-col gap-2 sm:flex-row sm:items-center",
            ),
            html.P(
                "Select a field name above to use it as the field.",
                className="text-xs text-muted",
            ),
            html.P(id="manual-pop-message", className="text-sm text-amber-700 dark:text-amber-300"),
        ],
        className="manual-pop flex flex-col gap-3",
    )


def page_layout(client: ApiClient, capture: str | None = None, usecase: str | None = None, **_query) -> html.Div:
    """Builds the page; `capture` and `usecase` from the query string preselect the choices."""
    captures, requirements, alerts, protocols, labeled = choices(client)
    return html.Div([*alerts, layout(captures, requirements, query_int(capture), usecase, protocols, labeled)])


# Wiring


def register(app, client: ApiClient) -> None:
    register_inspector(app, client, "manual", session_store="manual-start-time", grid="manual-grid")
    register_popup(app)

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
        State("manual-flags", "data"),
        State("manual-requirement", "value"),
        State("manual-flag-as", "value"),
        prevent_initial_call="initial_duplicate",
    )
    def resume(session, rows, capture_id, verdicts, requirement, flag_as):
        out = list(resume_review(client, session, rows, capture_id))
        if isinstance(out[0], list) and out[0]:
            # Reloaded packets show the verdicts you already marked.
            out[0] = rows_with_verdicts(out[0], verdicts, verdict_requirement(requirement, flag_as))
        return tuple(out)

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
        groups = grid_columns(requirements, requirement_id, bool(show_all), protocol)
        return with_verdict_column(groups), requirement_text(requirements, requirement_id)

    @app.callback(
        Output("manual-flag-as-box", "className"),
        Output("manual-flag-as", "value"),
        Input("manual-capture", "value"),
        State("manual-labeled-captures", "data"),
    )
    def mark_as(capture_id, labeled):
        return verdict_as_view(capture_id, labeled)

    @app.callback(
        Output("manual-field", "options"),
        Output("manual-field", "value"),
        Input("manual-requirement", "value"),
        Input("manual-flag-as", "value"),
        State("manual-requirements", "data"),
    )
    def fields(requirement, flag_as, requirements):
        return field_options(requirements or [], verdict_requirement(requirement, flag_as)), None

    @app.callback(Output("manual-fail", "disabled"), Input("manual-note", "value"))
    def fail_button(reason):
        return fail_disabled(reason)

    @app.callback(Output("manual-selection", "children"), Input("manual-grid", "selectedRows"))
    def selection(rows):
        return selection_text(rows)

    @app.callback(
        Output("manual-flags", "data"),
        Output("manual-message", "children"),
        Output("manual-grid", "selectedRows", allow_duplicate=True),
        Output("manual-note", "value"),
        Input("manual-pass", "n_clicks"),
        Input("manual-fail", "n_clicks"),
        Input({"type": "manual-remove", "index": ALL}, "n_clicks"),
        State("manual-flags", "data"),
        State("manual-requirement", "value"),
        State("manual-flag-as", "value"),
        State("manual-field", "value"),
        State("manual-note", "value"),
        State("manual-grid", "selectedRows"),
        prevent_initial_call=True,
    )
    def change_verdicts(_pass, _fail, _removes, verdicts, requirement, flag_as, field, note, rows):
        if not _clicked():
            return no_update, no_update, no_update, no_update
        verdicts = normalize_verdicts(verdicts)
        if ctx.triggered_id in ("manual-pass", "manual-fail"):
            verdict = "pass" if ctx.triggered_id == "manual-pass" else "fail"
            new, message = add_verdict(
                verdicts, verdict_requirement(requirement, flag_as), selected_packets(rows), verdict, note, field
            )
            if message:
                return new, message, no_update, no_update
            # A new verdict clears the selection and the reason, so the next one starts from nothing.
            return new, "", [], ""
        return remove_verdict(verdicts, ctx.triggered_id["index"]), "", no_update, no_update

    @app.callback(Output("manual-flags-list", "children"), Input("manual-flags", "data"))
    def show_verdicts(verdicts):
        return verdicts_view(verdicts)

    @app.callback(
        Output("manual-grid", "rowData", allow_duplicate=True),
        Input("manual-flags", "data"),
        Input("manual-requirement", "value"),
        Input("manual-flag-as", "value"),
        State("manual-grid", "rowData"),
        prevent_initial_call=True,
    )
    def show_marks(verdicts, requirement, flag_as, rows):
        if not rows:
            return no_update
        return rows_with_verdicts(rows, verdicts, verdict_requirement(requirement, flag_as))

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
    def submit_review(_clicks, session, verdicts, wizard):
        if not _clicked():
            return (no_update,) * 8
        body, alert, new_session, new_verdicts, review_id = submit(client, session, verdicts or [], time.time())
        if alert:
            return no_update, alert, no_update, no_update, no_update, no_update, no_update, no_update
        # The review is over: empty the table, so the page no longer looks mid-review. A guided check moves on.
        body, guided = guided_submit(body, wizard, session["capture_id"], review_id)
        return body, None, new_session, new_verdicts, [], [], "", guided


def register_popup(app) -> None:
    """Wires the verdict inputs in the packet popup (D81)."""

    @app.callback(
        Output("manual-pop-current", "children"),
        Output("manual-pop-remove", "className"),
        Input("manual-inspector-current", "data"),
        Input("manual-flags", "data"),
        Input("manual-requirement", "value"),
        Input("manual-flag-as", "value"),
    )
    def show_current(current, verdicts, requirement, flag_as):
        target = verdict_requirement(requirement, flag_as)
        return current_view(packet_verdict(verdicts, target, (current or {}).get("index")), target)

    @app.callback(
        Output("manual-pop-reason", "value"),
        Output("manual-pop-field", "options"),
        Output("manual-pop-field", "value"),
        Output("manual-pop-flag-as", "value"),
        Output("manual-pop-flag-as-box", "className"),
        Output("manual-pop-message", "children"),
        Input("manual-inspector-current", "data"),
        State("manual-requirement", "value"),
        State("manual-flag-as", "value"),
        State("manual-flag-as-box", "className"),
        State("manual-requirements", "data"),
        prevent_initial_call=True,
    )
    def reset_inputs(_current, requirement, flag_as, flag_as_box, requirements):
        # Each packet starts with a clear reason and field; the requirement and Mark as carry over (D81).
        options = field_options(requirements or [], verdict_requirement(requirement, flag_as))
        box = _FLAG_AS_BOX if flag_as_box != HIDDEN else HIDDEN
        return "", options, None, flag_as, box, ""

    @app.callback(
        Output("manual-flag-as", "value", allow_duplicate=True),
        Input("manual-pop-flag-as", "value"),
        State("manual-flag-as", "value"),
        prevent_initial_call=True,
    )
    def sync_flag_as(value, page_value):
        return no_update if value == page_value else value

    @app.callback(
        Output("manual-pop-field", "options", allow_duplicate=True),
        Output("manual-pop-field", "value", allow_duplicate=True),
        Input({"type": field_pick_type("manual"), "name": ALL}, "n_clicks"),
        State("manual-pop-field", "options"),
        prevent_initial_call=True,
    )
    def pick_field(_clicks, options):
        trigger = ctx.triggered_id
        # A field label that was only rendered, not clicked, reports no clicks.
        if not isinstance(trigger, dict) or not ctx.triggered[0]["value"]:
            return no_update, no_update
        name = trigger["name"]
        options = list(options or [])
        return (options if name in options else [*options, name]), name

    @app.callback(Output("manual-pop-fail", "disabled"), Input("manual-pop-reason", "value"))
    def pop_fail_button(reason):
        return fail_disabled(reason)

    @app.callback(
        Output("manual-flags", "data", allow_duplicate=True),
        Output("manual-pop-message", "children", allow_duplicate=True),
        Output("manual-inspector-advance", "data"),
        Input("manual-pop-pass", "n_clicks"),
        Input("manual-pop-fail", "n_clicks"),
        Input("manual-pop-remove", "n_clicks"),
        State("manual-flags", "data"),
        State("manual-inspector-current", "data"),
        State("manual-requirement", "value"),
        State("manual-flag-as", "value"),
        State("manual-pop-field", "value"),
        State("manual-pop-reason", "value"),
        prevent_initial_call=True,
    )
    def pop_verdict(_pass, _fail, _remove, verdicts, current, requirement, flag_as, field, reason):
        if not _clicked():
            return no_update, no_update, no_update
        verdicts = normalize_verdicts(verdicts)
        target = verdict_requirement(requirement, flag_as)
        packet = (current or {}).get("index")
        if ctx.triggered_id == "manual-pop-remove":
            return clear_verdict(verdicts, target, packet), "", no_update
        verdict = "pass" if ctx.triggered_id == "manual-pop-pass" else "fail"
        new, message = set_verdict(verdicts, target, packet, verdict, reason, field)
        if message:
            return no_update, message, no_update
        # A verdict moves the popup on to the next packet (D81).
        return new, "", {"packet": packet, "n": time.time()}
