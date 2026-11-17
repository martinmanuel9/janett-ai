"""Citation chips and the citation panel: how a rule's quotes from the spec show on a page.

A chip names one cited place, such as "RFC 8200 §3" or "DIS p. 42". A verified chip carries a check, an unverified
chip says why it can't be checked, and an invalid chip warns. A click opens a side panel with the whole page or
section and the quote marked. Rules, Compare, and AI analysis each lay out a panel with `citation_panel(prefix)` and
wire it with `register_citations`, so every ID belongs to one page. Code, not the AI, decides each chip's status.
"""

import json

from dash import ALL, Input, Output, ctx, dcc, html, no_update

from janett_ai.ui.client import ApiClient, ApiError
from janett_ai.ui.common import BUTTON, icon

PICK_CITATION = "Select a citation to read it in the spec."
CHIPS_CLASS = "citation-chips flex flex-wrap items-center gap-1.5"
NO_OFFSET = -1  # A chip ID can't hold None, so a quote without a place in the page carries -1.
_CHIP = (
    "inline-flex max-w-full items-center gap-1 rounded-md border px-1.5 py-0.5 text-xs transition-colors"
    " focus-visible:outline-2 focus-visible:outline-violet-500"
)
_CHIP_STATUS = {
    "verified": "border-line bg-raised text-fg hover:border-emerald-500",
    "unverified": "border-line bg-raised text-muted hover:border-violet-500",
    "invalid": "border-amber-500/50 bg-amber-500/10 text-amber-700 hover:border-amber-500 dark:text-amber-300",
}
_STATUS_LINE = {
    "verified": "Verified: the quote appears exactly at this place in the spec.",
    "unverified": "Unverified: code couldn't check the quote against this page.",
    "invalid": "Invalid: the quote doesn't match this page.",
}
_PANEL = (
    "citation-panel fixed inset-y-0 right-0 z-40 flex w-full max-w-md flex-col border-l border-line bg-surface"
    " shadow-2xl shadow-black/20"
)
_MARK = "citation-mark rounded bg-amber-300/60 px-0.5 text-fg dark:bg-amber-400/30"
# Scrolls the quote to the middle of the panel once the page text has rendered.
_SCROLL = (
    "function (_body) {"
    " setTimeout(function () {"
    " var mark = document.querySelector('#%s .citation-mark');"
    " if (mark) { mark.scrollIntoView({block: 'center'}); }"
    " }, 0);"
    " return null; }"
)


def citation_ids(prefix: str) -> dict[str, str]:
    """Returns the IDs of a page's citation panel parts, each starting with the page's `prefix`."""
    return {part: f"{prefix}-{part}" for part in ("panel", "title", "body", "close", "scrolled")}


def chip_type(prefix: str) -> str:
    """Returns the pattern-matching `type` of a page's citation chips."""
    return f"{prefix}-chip"


def citation_panel(prefix: str) -> html.Aside:
    """Lays out a page's citation panel: closed, with a title, a close button, and the page text."""
    ids = citation_ids(prefix)
    header = html.Div(
        [
            html.Div(PICK_CITATION, id=ids["title"], className="min-w-0"),
            html.Button("Close", id=ids["close"], n_clicks=0, className=BUTTON),
        ],
        className="flex items-start justify-between gap-3 border-b border-line px-5 py-4",
    )
    return html.Aside(
        [
            header,
            html.Div(id=ids["body"], className="flex-1 overflow-y-auto px-5 py-4"),
            dcc.Store(id=ids["scrolled"]),  # Only gives the scroll callback an output.
        ],
        id=ids["panel"],
        hidden=True,
        className=_PANEL,
        **{"aria-label": "Spec citation"},
    )


def _chip(prefix: str, citation: dict, owner: str, n: int) -> html.Button:
    status = citation.get("status") or "unverified"
    start, end = citation.get("start"), citation.get("end")
    parts: list = []
    if status == "verified":
        parts.append(icon("check", "size-3 text-emerald-600 dark:text-emerald-400"))
    elif status == "invalid":
        parts.append(icon("info", "size-3"))
    parts.append(html.Span(citation["label"], className="font-mono"))
    if status == "unverified" and citation.get("reason"):
        parts.append(html.Span(citation["reason"], className="font-sans"))
    title = {
        "verified": f"Verified: the quote is in {citation['label']}",
        "invalid": citation.get("reason") or _STATUS_LINE["invalid"],
    }.get(status, citation.get("reason") or _STATUS_LINE["unverified"])
    return html.Button(
        parts,
        id={
            "type": chip_type(prefix),
            "corpus": citation["corpus"],
            "page": str(citation["page"]),
            "start": NO_OFFSET if start is None else start,
            "end": NO_OFFSET if end is None else end,
            "status": status,
            "owner": owner,
            "n": n,
        },
        n_clicks=0,
        title=title,
        className=f"{_CHIP} {_CHIP_STATUS.get(status, _CHIP_STATUS['unverified'])}",
    )


def citation_chips(prefix: str, citations: list[dict], owner: str = "") -> html.Div:
    """Builds a clickable chip for each citation that opens the page's citation panel.

    `owner` tells apart chips that cite the same place for different rules, so their IDs stay unique on a page.
    Each chip's ID also carries its index `n`, because two citations of one page can share a place and a status.
    """
    return html.Div([_chip(prefix, c, owner, n) for n, c in enumerate(citations)], className=CHIPS_CLASS)


def highlighted(text: str, start: int | None, end: int | None) -> list:
    """Returns the text before the quote, an `html.Mark` with the quote, and the text after.

    Without a usable span, such as no offsets or offsets outside the text, returns the text unmarked.
    """
    if start is None or end is None or not 0 <= start < end <= len(text):
        return [text]
    return [text[:start], html.Mark(text[start:end], className=_MARK), text[end:]]


def _title(label: str, corpus: str) -> html.Div:
    return html.Div(
        [
            html.H2(label, className="text-base font-semibold text-fg"),
            html.P("DIS standard" if corpus == "dis" else "IPv6 RFC", className="text-xs text-muted"),
        ]
    )


def open_citation(
    client: ApiClient, corpus: str, page: str, start: int, end: int, status: str
) -> tuple[bool, html.Div, html.Div]:
    """Fetches a spec page; returns `(hidden, title, body)` for the panel. An API error shows in the panel."""
    key: int | str = int(page) if corpus == "dis" and page.isdigit() else page
    try:
        spec = client.spec_page(corpus, key)
    except ApiError as exc:
        label = f"DIS p. {page}" if corpus == "dis" else f"RFC {page}"
        return False, _title(label, corpus), html.Div(html.P(exc.message, className="text-sm text-fg"), role="alert")
    body = html.Div(
        [
            html.P(
                _STATUS_LINE.get(status, _STATUS_LINE["unverified"]),
                className="citation-status mb-3 text-xs text-muted",
            ),
            html.Pre(
                highlighted(spec["text"], None if start == NO_OFFSET else start, None if end == NO_OFFSET else end),
                className="citation-text whitespace-pre-wrap break-words font-sans text-sm leading-relaxed text-fg",
            ),
        ]
    )
    return False, _title(spec["label"], corpus), body


def register_citations(app, client: ApiClient, prefix: str) -> None:
    """Wires a page's citation panel: its chips open it, and **Close** closes it."""
    ids = citation_ids(prefix)
    chip = {
        "type": chip_type(prefix),
        "corpus": ALL,
        "page": ALL,
        "start": ALL,
        "end": ALL,
        "status": ALL,
        "owner": ALL,
        "n": ALL,
    }

    @app.callback(
        Output(ids["panel"], "hidden"),
        Output(ids["title"], "children"),
        Output(ids["body"], "children"),
        Input(chip, "n_clicks"),
        Input(ids["close"], "n_clicks"),
        prevent_initial_call=True,
    )
    def cite(_chips, _close):
        trigger = ctx.triggered_id
        if trigger == ids["close"]:
            return True, no_update, no_update
        # A chip that was only rendered, not clicked, reports no clicks. The clicks come from the chips' own values,
        # not from `ctx.triggered`, whose value comes back empty for an ID with a non-ASCII character, such as "§".
        clicks = {json.dumps(i["id"], sort_keys=True): n for i, n in zip(ctx.inputs_list[0], _chips, strict=True)}
        if isinstance(trigger, dict) and clicks.get(json.dumps(trigger, sort_keys=True)):
            return open_citation(
                client, trigger["corpus"], trigger["page"], trigger["start"], trigger["end"], trigger["status"]
            )
        return (no_update,) * 3

    app.clientside_callback(
        _SCROLL % ids["panel"],
        Output(ids["scrolled"], "data"),
        Input(ids["body"], "children"),
        prevent_initial_call=True,
    )
