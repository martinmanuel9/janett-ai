"""The packet inspector: a side panel that shows one packet as collapsible protocol sections.

Manual review, AI analysis, and Compare each lay out their own panel with `inspector_panel(prefix)` and wire it with
`register_inspector`, so every ID belongs to one page and no output has two callbacks. The panel opens from a click on
a packet grid row or on a packet-number chip from `packet_chips`. It shows values as they are: it never marks,
colors, or sorts a value to hint at a planted fault (D34, D46).
"""

from dash import ALL, Input, Output, State, ctx, dcc, html, no_update

from janett_ai.ui.client import ApiClient, ApiError
from janett_ai.ui.common import BUTTON

OPEN_SECTIONS = {"header"}
MAX_CHIPS = 20
PICK_PACKET = "Select a packet to inspect it."
_PROTOCOL_NAMES = {"dis": "DIS", "ipv6": "IPv6"}
# The grid column whose packet numbers open the inspector. Its cell renderer, `PacketLink` in
# `assets/dashAgGridComponentFunctions.js`, keeps the click from selecting the row, so inspecting a packet never adds
# it to a flag. It reports the click into the page's pick store with `dash_clientside.set_props`, not through the
# grid's `cellRendererData`: Dash AG Grid 35.3 passes that prop on to AG Grid, which logs a warning for each click.
PACKET_COLUMN = "index"
PACKET_RENDERER = "PacketLink"
# Every packet number looks the same, so the link style never hints at a planted fault.
PACKET_LINK = (
    "cursor-pointer font-mono text-violet-700 underline decoration-dotted underline-offset-2 dark:text-violet-300"
    " focus-visible:outline-2 focus-visible:outline-violet-500"
)


def packet_column(column: dict, prefix: str) -> dict:
    """Turns a grid's packet-number column into links that open the page's inspector, without selecting the row."""
    return {
        **column,
        "cellRenderer": PACKET_RENDERER,
        "cellRendererParams": {"className": PACKET_LINK, "pickId": inspector_ids(prefix)["pick"]},
        "headerTooltip": "Select a packet number to inspect the packet.",
    }


_CHIP = (
    "inline-flex min-w-7 items-center justify-center rounded-md border border-line bg-raised px-1.5 py-0.5 font-mono"
    " text-xs text-fg transition-colors hover:border-violet-500 hover:text-violet-700 dark:hover:text-violet-300"
    " focus-visible:outline-2 focus-visible:outline-violet-500"
)
_PANEL = (
    "inspector-panel fixed inset-y-0 right-0 z-40 flex w-full max-w-md flex-col border-l border-line bg-surface"
    " shadow-2xl shadow-black/20"
)


def inspector_ids(prefix: str) -> dict[str, str]:
    """Returns the IDs of a page's inspector parts, each starting with the page's `prefix`."""
    return {part: f"{prefix}-inspector-{part}" for part in ("panel", "title", "body", "close", "pick")}


def chip_type(prefix: str) -> str:
    """Returns the pattern-matching `type` of a page's packet-number chips."""
    return f"{prefix}-packet"


def inspector_panel(prefix: str) -> html.Aside:
    """Lays out a page's inspector: a closed side panel with a title, a close button, and the packet's sections."""
    ids = inspector_ids(prefix)
    header = html.Div(
        [
            html.Div(PICK_PACKET, id=ids["title"], className="min-w-0"),
            html.Button("Close", id=ids["close"], n_clicks=0, className=BUTTON),
        ],
        className="flex items-start justify-between gap-3 border-b border-line px-5 py-4",
    )
    return html.Aside(
        [
            header,
            html.Div(id=ids["body"], className="flex-1 overflow-y-auto px-5 py-4"),
            # A grid's packet-number links write `{index, timestamp}` here.
            dcc.Store(id=ids["pick"]),
        ],
        id=ids["panel"],
        hidden=True,
        className=_PANEL,
        **{"aria-label": "Packet inspector"},
    )


def packet_chips(prefix: str, capture_id: int, packets: list[int], owner: str = "") -> html.Div:
    """Builds a clickable chip for each packet number, up to 20, that opens the page's inspector.

    `owner` tells apart chips for the same packet in different places on a page, so their IDs stay unique.
    """
    shown = packets[:MAX_CHIPS]
    chips: list = [
        html.Button(
            str(number),
            id={"type": chip_type(prefix), "capture": capture_id, "index": number, "owner": owner},
            n_clicks=0,
            title=f"Inspect packet {number}",
            className=_CHIP,
        )
        for number in shown
    ]
    if len(packets) > len(shown):
        chips.append(html.Span(f"and {len(packets) - len(shown)} more", className="text-xs text-muted"))
    return html.Div(chips, className="inspector-chips flex flex-wrap items-center gap-1.5")


def _field(field: dict) -> html.Div:
    value = [html.Span(field["value"], className="break-words font-mono text-sm text-fg")]
    raw = field.get("raw")
    if raw is not None and str(raw) != field["value"]:
        value.append(html.Span(f"Raw {raw}", className="break-all font-mono text-xs text-muted"))
    return html.Div(
        [
            html.Dt(field["label"], className="text-xs font-medium text-muted"),
            html.Dd(value, className="flex flex-col gap-0.5"),
        ],
        className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] gap-3 py-1.5",
    )


def _bytes(hex_text: str) -> html.Details:
    return html.Details(
        [
            html.Summary(
                "Show bytes",
                className="cursor-pointer text-xs font-medium text-muted hover:text-fg focus-visible:outline-2"
                " focus-visible:outline-violet-500",
            ),
            html.Pre(
                hex_text,
                className="mt-2 overflow-x-auto rounded-lg border border-line bg-raised/60 px-3 py-2 font-mono"
                " text-xs leading-relaxed text-fg",
            ),
        ],
        className="mt-2",
    )


def section_view(section: dict) -> html.Details:
    """Shows one section as a collapsible block of its fields, with its bytes behind **Show bytes**."""
    body = [html.Dl([_field(f) for f in section["fields"]], className="divide-y divide-line")]
    if section.get("hex"):
        body.append(_bytes(section["hex"]))
    return html.Details(
        [
            html.Summary(section["title"], className="cursor-pointer py-2 text-sm font-semibold text-fg"),
            html.Div(body, className="pb-3"),
        ],
        open=section["key"] in OPEN_SECTIONS,
        className=f"inspector-section inspector-{section['key']} border-b border-line last:border-b-0",
    )


def packet_view(packet: dict) -> html.Div:
    """Shows a packet from `GET /captures/{id}/packets/{index}` as its protocol sections."""
    return html.Div([section_view(s) for s in packet["sections"]], className="flex flex-col")


def _title(index: int, protocol: str | None = None) -> html.Div:
    parts = [html.H2(f"Packet {index}", className="text-base font-semibold text-fg")]
    if protocol:
        parts.append(
            html.P(f"{_PROTOCOL_NAMES.get(protocol, protocol)} packet, by section", className="text-xs text-muted")
        )
    return html.Div(parts)


def open_packet(client: ApiClient, capture_id: int, index: int) -> tuple[bool, html.Div, html.Div]:
    """Fetches a packet; returns `(hidden, title, body)` for the inspector. An API error shows in the panel."""
    try:
        packet = client.packet(capture_id, index)
    except ApiError as exc:
        return False, _title(index), html.Div(html.P(exc.message, className="text-sm text-fg"), role="alert")
    return False, _title(index, packet.get("protocol")), packet_view(packet)


def clicked_packet(pick: dict | None) -> int | None:
    """Reads the packet index that a grid's packet-number link wrote to the pick store, or None when there's none."""
    index = (pick or {}).get("index")
    return index if isinstance(index, int) and not isinstance(index, bool) else None


def register_inspector(app, client: ApiClient, prefix: str, session_store: str | None = None) -> None:
    """Wires a page's inspector: its chips and, with `session_store`, its grid's packet numbers open it.

    **Close** closes it. A grid's packets come from the capture in `session_store`, a store whose data is
    `{capture_id, ...}`; its packet numbers come from `packet_column(column, prefix)`.
    """
    ids = inspector_ids(prefix)
    inputs = [
        Input({"type": chip_type(prefix), "capture": ALL, "index": ALL, "owner": ALL}, "n_clicks"),
        Input(ids["close"], "n_clicks"),
    ]
    states = []
    if session_store is not None:
        inputs.append(Input(ids["pick"], "data"))
        states.append(State(session_store, "data"))

    @app.callback(
        Output(ids["panel"], "hidden"),
        Output(ids["title"], "children"),
        Output(ids["body"], "children"),
        *inputs,
        *states,
        prevent_initial_call=True,
    )
    def inspect(*args):
        nothing = (no_update,) * 3
        trigger = ctx.triggered_id
        if trigger == ids["close"]:
            return True, no_update, no_update
        if trigger == ids["pick"]:
            pick, session = args[2], args[3]
            index = clicked_packet(pick)
            if index is None or not session:
                return nothing
            return open_packet(client, session["capture_id"], index)
        # A chip that was only rendered, not clicked, reports no clicks.
        if isinstance(trigger, dict) and ctx.triggered[0]["value"]:
            return open_packet(client, trigger["capture"], trigger["index"])
        return nothing
