"""The RAG Knowledge page: search the standard's passages and browse the imported standard requirements.

The two tabs are links (`?tab=passages` and `?tab=requirements`), so a tab survives a reload. Text comes from the
database at runtime only.
"""

import dash_ag_grid as dag
from dash import Input, Output, State, ctx, dcc, html, no_update

from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import BUTTON, CARD, LABEL, SECTION_HINT, SECTION_TITLE, _clicked, _guarded
from janett_ai.ui.pages.ai_views import empty_note
from janett_ai.ui.pages.knowledge_views import (
    CORPORA,
    LEVELS,
    NO_STANDARD_REQUIREMENTS,
    PAGE_SIZE,
    STATUSES,
    grid_rows,
    page_buttons,
    passage_cards,
    range_label,
    requirement_columns,
)

TABS = {"passages": "Standard passages", "requirements": "Standard requirements"}
_DROPDOWN = "jn-dropdown"
_INPUT = (
    "h-9 w-full rounded-lg border border-line bg-bg px-3 text-sm text-fg placeholder:text-muted"
    " focus-visible:outline-2 focus-visible:outline-violet-500"
)
_TAB = "rounded-lg px-3 py-1.5 text-sm font-medium focus-visible:outline-2 focus-visible:outline-violet-500"
_TAB_IDLE = _TAB + " text-muted hover:bg-raised hover:text-fg"
_TAB_ACTIVE = _TAB + " bg-violet-500/10 text-violet-700 dark:text-violet-300"


def active_tab(tab: str | None) -> str:
    """Returns the tab that `?tab=` names, or the first tab for anything else."""
    return tab if tab in TABS else "passages"


def _labeled(label: str, control) -> html.Div:
    return html.Div([html.Label(label, className=LABEL), control])


def _tabs(active: str) -> html.Nav:
    return html.Nav(
        [
            dcc.Link(
                label,
                href=f"/knowledge?tab={key}",
                id=f"knowledge-tab-{key}",
                className=_TAB_ACTIVE if key == active else _TAB_IDLE,
            )
            for key, label in TABS.items()
        ],
        className="flex gap-1 border-b border-line pb-2",
        **{"aria-label": "RAG Knowledge"},
    )


def _passages_tab() -> html.Section:
    return html.Section(
        [
            html.H2("Standard passages", className=SECTION_TITLE),
            html.P("Search the indexed text of the DIS standard and the IPv6 RFCs.", className=SECTION_HINT),
            html.Div(
                [
                    _labeled(
                        "Corpus",
                        dcc.Dropdown(
                            id="knowledge-corpus", options=CORPORA, value="dis", clearable=False, className=_DROPDOWN
                        ),
                    ),
                    _labeled(
                        "Search",
                        dcc.Input(
                            id="knowledge-passage-q",
                            type="search",
                            debounce=True,
                            placeholder="Search the passages",
                            className=_INPUT,
                        ),
                    ),
                ],
                className="mt-4 grid gap-4 sm:grid-cols-[minmax(0,14rem)_minmax(0,1fr)]",
            ),
            html.Div(passage_cards([], ""), id="knowledge-passages", className="mt-4"),
        ],
        className=f"{CARD} p-5",
    )


def _grid(rows: list[dict]) -> dag.AgGrid:
    return dag.AgGrid(
        id="knowledge-grid",
        rowData=grid_rows(rows),
        columnDefs=requirement_columns(),
        defaultColDef={"sortable": True, "resizable": True, "wrapHeaderText": True, "autoHeaderHeight": True},
        getRowId="params.data.requirement_id + '@' + params.data.revision",
        dashGridOptions={"domLayout": "autoHeight", "animateRows": False, "tooltipShowDelay": 300},
    )


def _requirements_tab(client: ApiClient) -> html.Section:
    first, alert = _guarded(lambda: client.standard_requirements(limit=PAGE_SIZE))
    head = [
        html.H2("Standard requirements", className=SECTION_TITLE),
        html.P("The requirements imported from the standard. Search by words or meaning.", className=SECTION_HINT),
    ]
    if alert:
        return html.Section([*head, alert], className=f"{CARD} p-5")
    empty = first["total"] == 0
    # With nothing imported, the note replaces the controls. They stay in the layout for their callbacks.
    note = html.Div(empty_note(NO_STANDARD_REQUIREMENTS), id="knowledge-empty", className="mt-4") if empty else None
    return html.Section(
        [
            *head,
            note,
            html.Div(_requirement_controls(first, empty), className="hidden" if empty else ""),
        ],
        className=f"{CARD} p-5",
    )


def _requirement_controls(first: dict, empty: bool) -> list:
    prev_off, next_off = page_buttons(0, len(first["rows"]), first["total"])
    return [
        html.Div(
            [
                _labeled(
                    "Search",
                    dcc.Input(
                        id="knowledge-q",
                        type="search",
                        debounce=True,
                        placeholder="Search the requirements",
                        className=_INPUT,
                    ),
                ),
                _labeled(
                    "Level",
                    dcc.Dropdown(
                        id="knowledge-level",
                        options=LEVELS,
                        placeholder="All levels",
                        className=_DROPDOWN,
                    ),
                ),
                _labeled(
                    "Status",
                    dcc.Dropdown(
                        id="knowledge-status",
                        options=STATUSES,
                        placeholder="All statuses",
                        className=_DROPDOWN,
                    ),
                ),
            ],
            className="mt-4 grid gap-4 sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_minmax(0,1fr)]",
        ),
        html.Div(
            [
                html.Span(
                    range_label(0, len(first["rows"]), first["total"], first["ranked"]),
                    id="knowledge-range",
                    className="text-sm text-muted",
                ),
                html.Div(
                    [
                        html.Button("Previous", id="knowledge-prev", n_clicks=0, disabled=prev_off, className=BUTTON),
                        html.Button("Next", id="knowledge-next", n_clicks=0, disabled=next_off, className=BUTTON),
                    ],
                    className="flex gap-2",
                ),
            ],
            className="mt-4 mb-2 flex items-center justify-between gap-3",
        ),
        _grid(first["rows"]),
        dcc.Store(id="knowledge-offset", data=0),
    ]


# Layout


def layout(client: ApiClient, tab: str | None = None, **_query) -> html.Div:
    active = active_tab(tab)
    return html.Div(
        [
            html.Div(
                [
                    html.H1("RAG Knowledge", className="text-2xl font-semibold tracking-tight text-fg"),
                    html.P(
                        "The text the agent retrieves from: passages of the standard and its requirements.",
                        className="mt-1 max-w-2xl text-sm text-muted",
                    ),
                ]
            ),
            _tabs(active),
            # Both tabs are in the layout, so their callbacks always find their components.
            html.Div(_passages_tab(), className="" if active == "passages" else "hidden"),
            html.Div(_requirements_tab(client), className="" if active == "requirements" else "hidden"),
        ],
        className="flex flex-col gap-6",
    )


# Wiring


def search_requirements(
    client: ApiClient, q: str | None, level: str | None, status: str | None, offset: int
) -> tuple[dict | None, html.Div | None]:
    """Fetches one page of standard requirements for the grid."""
    return _guarded(
        lambda: client.standard_requirements(
            q=(q or "").strip(), level=level, status=status, limit=PAGE_SIZE, offset=offset
        )
    )


def next_offset(trigger: str | None, clicked: bool, offset: int | None) -> int | None:
    """Returns the offset to fetch: Previous and Next move one page, and a new search or filter starts over.

    Returns None for a Previous or Next trigger that wasn't a real click.
    """
    offset = offset or 0
    if trigger not in ("knowledge-prev", "knowledge-next"):
        return 0
    if not clicked:
        return None
    return offset + PAGE_SIZE if trigger == "knowledge-next" else max(0, offset - PAGE_SIZE)


def register(app, client: ApiClient) -> None:
    @app.callback(
        Output("knowledge-passages", "children"),
        Output("alert", "children", allow_duplicate=True),
        Input("knowledge-passage-q", "value"),
        Input("knowledge-corpus", "value"),
        prevent_initial_call=True,
    )
    def passages(q, corpus):
        if not (q or "").strip():
            return passage_cards([], ""), None
        found, alert = _guarded(lambda: client.passages(corpus or "dis", q.strip()))
        return (no_update, alert) if alert else (passage_cards(found, q), None)

    @app.callback(
        Output("knowledge-grid", "rowData"),
        Output("knowledge-range", "children"),
        Output("knowledge-offset", "data"),
        Output("knowledge-prev", "disabled"),
        Output("knowledge-next", "disabled"),
        Output("alert", "children", allow_duplicate=True),
        Input("knowledge-q", "value"),
        Input("knowledge-level", "value"),
        Input("knowledge-status", "value"),
        Input("knowledge-prev", "n_clicks"),
        Input("knowledge-next", "n_clicks"),
        State("knowledge-offset", "data"),
        prevent_initial_call=True,
    )
    def requirements(q, level, status, _prev, _next, offset):
        """Refills the grid. A new search or filter starts at the first page; Previous and Next move one page."""
        offset = next_offset(ctx.triggered_id, _clicked(), offset)
        if offset is None:
            return (no_update,) * 6
        found, alert = search_requirements(client, q, level, status, offset)
        if alert:
            return (no_update,) * 5 + (alert,)
        rows = found["rows"]
        prev_off, next_off = page_buttons(offset, len(rows), found["total"])
        label = range_label(offset, len(rows), found["total"], found["ranked"])
        return grid_rows(rows), label, offset, prev_off, next_off, None
