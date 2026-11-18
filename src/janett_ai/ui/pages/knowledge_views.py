"""The RAG Knowledge page's views: pure functions from API rows to Dash components and grid data.

`janett_ai.ui.pages.knowledge` lays the page out and wires the callbacks. The related-requirements strip on the
New check cards also comes from here.
"""

from dash import html

from janett_ai.ui.pages.ai_views import empty_note

PAGE_SIZE = 50
LEVELS = ["shall", "should", "may"]
NO_STANDARD_REQUIREMENTS = (
    "No standard requirements yet. Run `scripts/import-standard-requirements.sh` on the host to import them."
)
NO_MATCHES = "No standard requirements match."
NO_PASSAGES = "No passages match."
ENTER_QUERY = "Enter words to search the passages."
CORPORA = [{"label": "DIS standard", "value": "dis"}, {"label": "IPv6 RFCs", "value": "ipv6"}]

_LEVEL_CLASSES = {
    "shall": "border-red-500/40 bg-red-500/10 text-red-700 dark:text-red-300",
    "should": "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    "may": "border-line bg-raised text-muted",
}
_BADGE = "inline-flex items-center rounded-full border px-1.5 py-0.5 text-xs font-medium"


def requirement_columns() -> list[dict]:
    """Returns the requirements grid's columns. The text shows in full on hover."""
    return [
        {"field": "requirement_id", "headerName": "ID", "minWidth": 100, "maxWidth": 140},
        {"field": "revision", "headerName": "Revision", "minWidth": 90, "maxWidth": 110},
        {"field": "level", "headerName": "Level", "minWidth": 90, "maxWidth": 110},
        {"field": "status", "headerName": "Status", "minWidth": 100, "maxWidth": 130},
        {"field": "pdu_types", "headerName": "PDU types", "minWidth": 110, "maxWidth": 160},
        {"field": "fields", "headerName": "Fields", "minWidth": 140, "maxWidth": 240},
        {"field": "text", "headerName": "Text", "flex": 3, "minWidth": 300, "tooltipField": "text"},
    ]


def grid_rows(rows: list[dict]) -> list[dict]:
    """Flattens API rows for the grid: the list columns become comma-separated text."""
    return [
        {
            "requirement_id": r["requirement_id"],
            "revision": r["revision"],
            "level": r["level"],
            "status": r["status"],
            "pdu_types": ", ".join(str(t) for t in r.get("pdu_types") or []),
            "fields": ", ".join(r.get("fields") or []),
            "text": r["text"],
        }
        for r in rows
    ]


def range_label(offset: int, shown: int, total: int, ranked: bool) -> str:
    """Says which rows the grid shows. A ranked total is a lower bound, so it reads "the best matches"."""
    if shown == 0:
        return NO_MATCHES
    span = f"Showing {offset + 1}–{offset + shown}"
    return f"{span} of the best matches" if ranked else f"{span} of {total}"


def page_buttons(offset: int, shown: int, total: int, limit: int = PAGE_SIZE) -> tuple[bool, bool]:
    """Returns whether the Previous and Next buttons are disabled."""
    return offset <= 0, shown < limit or offset + shown >= total


def status_options(rows: list[dict]) -> list[str]:
    """Lists the distinct statuses of `rows`, sorted."""
    return sorted({r["status"] for r in rows})


def passage_cards(passages: list[dict], q: str) -> html.Div:
    """Builds the passage results: one card per chunk with its page."""
    if not q.strip():
        return empty_note(ENTER_QUERY)
    if not passages:
        return empty_note(NO_PASSAGES)
    return html.Div(
        [
            html.Article(
                [
                    html.Div(f"Page {p['page']}", className="text-xs font-medium text-muted"),
                    html.P(p["text"], className="mt-1 text-sm whitespace-pre-wrap text-fg"),
                ],
                className="rounded-lg border border-line bg-surface px-4 py-3",
            )
            for p in passages
        ],
        className="flex flex-col gap-2",
    )


def related_strip(rows: list[dict]) -> list:
    """Builds the "Related standard requirements" strip of a requirement card, or nothing for no rows.

    Each ID shows its level. The text appears on hover.
    """
    if not rows:
        return []
    items = [
        html.Span(
            [
                html.Span(r["requirement_id"], className="font-mono text-xs text-fg"),
                html.Span(r["level"], className=f"{_BADGE} {_LEVEL_CLASSES.get(r['level'], _LEVEL_CLASSES['may'])}"),
            ],
            title=r["text"],
            className="inline-flex items-center gap-1.5",
        )
        for r in rows[:5]
    ]
    return [
        html.Span("Related standard requirements", className="mt-2 block text-xs font-medium text-muted"),
        html.Span(items, className="mt-1 flex flex-wrap gap-x-3 gap-y-1"),
    ]
