"""The packet inspector: a popup that shows one packet as collapsible protocol sections (D81).

Manual review, AI Enabler, and Compare each lay out their own popup with `inspector_panel(prefix)` and wire it with
`register_inspector`, so every ID belongs to one page and no output has two callbacks. The popup opens from a click on
a packet-number chip from `packet_chips`, and on Manual review from a click on a packet grid row. There, it also holds
the verdict inputs in its footer and moves through the grid's rows with **Previous**, **Next**, and the arrow keys.
It shows values as they are: it never marks, colors, or sorts a value to hint at a planted fault (D34, D46).
"""

from dash import ALL, Input, Output, State, ctx, dcc, html, no_update

from janett_ai.ui.client import ApiClient, ApiError
from janett_ai.ui.common import BUTTON
from janett_ui import Dialog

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
_FIELD_PICK = (
    "inspector-field-pick cursor-pointer rounded text-left text-xs font-medium text-muted underline decoration-dotted"
    " underline-offset-2 hover:text-violet-700 focus-visible:outline-2 focus-visible:outline-violet-500"
    " dark:hover:text-violet-300"
)
# AG Grid's own checkbox column. A click there selects the row and never opens the popup.
SELECTION_COLUMN = "ag-Grid-SelectionColumn"


def inspector_ids(prefix: str) -> dict[str, str]:
    """Returns the IDs of a page's inspector parts, each starting with the page's `prefix`.

    `panel` is the popup, `body` its sections, `pick` the store a grid's packet-number links write, `current` the
    open packet as `{capture_id, index}`, and `advance` a store a page writes to show the next packet.
    """
    return {part: f"{prefix}-inspector-{part}" for part in ("panel", "body", "pick", "current", "advance")}


def field_pick_type(prefix: str) -> str:
    """Returns the pattern-matching `type` of the field labels a popup with field picking makes clickable."""
    return f"{prefix}-field-pick"


def chip_type(prefix: str) -> str:
    """Returns the pattern-matching `type` of a page's packet-number chips."""
    return f"{prefix}-packet"


def inspector_panel(prefix: str, footer=None, navigable: bool = False) -> html.Div:
    """Lays out a page's inspector: a closed popup for the packet's sections, and the stores that drive it.

    `footer` sits pinned under the sections, such as Manual review's verdict inputs. With `navigable`, the arrow keys
    ask for the previous and next packet.
    """
    ids = inspector_ids(prefix)
    if navigable:
        nav = html.Div(
            [
                html.Button("Previous", id=f"{prefix}-inspector-previous", n_clicks=0, className=BUTTON),
                html.Span("Arrow keys move too", className="hidden text-xs text-muted sm:inline"),
                html.Button("Next", id=f"{prefix}-inspector-next", n_clicks=0, className=BUTTON),
            ],
            className="inspector-nav mb-3 flex items-center justify-between gap-3",
        )
        footer = html.Div([nav, footer]) if footer is not None else nav
    return html.Div(
        [
            Dialog(
                id=ids["panel"],
                open=False,
                title=PICK_PACKET,
                children=html.Div(id=ids["body"]),
                footer=footer,
                navigable=navigable,
                className="inspector-panel",
            ),
            # A grid's packet-number links write `{index, timestamp}` here.
            dcc.Store(id=ids["pick"]),
            dcc.Store(id=ids["current"]),
            dcc.Store(id=ids["advance"]),
        ]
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


def _field(field: dict, pick: str | None = None) -> html.Div:
    value = [html.Span(field["value"], className="break-words font-mono text-sm text-fg")]
    raw = field.get("raw")
    if raw is not None and str(raw) != field["value"]:
        value.append(html.Span(f"Raw {raw}", className="break-all font-mono text-xs text-muted"))
    label = field["label"]
    if pick is not None and field.get("name"):
        label = html.Button(
            field["label"],
            id={"type": pick, "name": field["name"]},
            n_clicks=0,
            title=f"Use {field['label']} as the verdict's field",
            className=_FIELD_PICK,
        )
    return html.Div(
        [
            html.Dt(label, className="text-xs font-medium text-muted"),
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


def section_view(section: dict, pick: str | None = None) -> html.Details:
    """Shows one section as a collapsible block of its fields, with its bytes behind **Show bytes**.

    With `pick`, a field pattern type, each field label is a button that picks the field.
    """
    body = [html.Dl([_field(f, pick) for f in section["fields"]], className="divide-y divide-line")]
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


def packet_view(packet: dict, pick: str | None = None) -> html.Div:
    """Shows a packet from `GET /captures/{id}/packets/{index}` as its protocol sections."""
    return html.Div([section_view(s, pick) for s in packet["sections"]], className="flex flex-col")


def _description(protocol: str | None) -> str:
    return f"{_PROTOCOL_NAMES.get(protocol, protocol)} packet, by section" if protocol else ""


def open_packet(
    client: ApiClient, capture_id: int, index: int, pick: str | None = None
) -> tuple[bool, str, str, html.Div, dict]:
    """Fetches a packet; returns `(open, title, description, body, current)` for the popup.

    An API error shows in the popup. `current` is `{capture_id, index}`.
    """
    current = {"capture_id": capture_id, "index": index}
    try:
        packet = client.packet(capture_id, index)
    except ApiError as exc:
        return (
            True,
            f"Packet {index}",
            "",
            html.Div(html.P(exc.message, className="text-sm text-fg"), role="alert"),
            current,
        )
    return True, f"Packet {index}", _description(packet.get("protocol")), packet_view(packet, pick), current


def clicked_packet(pick: dict | None) -> int | None:
    """Reads the packet index that a grid's packet-number link wrote to the pick store, or None when there's none."""
    index = (pick or {}).get("index")
    return index if isinstance(index, int) and not isinstance(index, bool) else None


def clicked_row(cell: dict | None) -> int | None:
    """Reads the packet index of a grid cell click, or None for a click on the checkbox column or without a row."""
    if not cell or cell.get("colId") == SELECTION_COLUMN:
        return None
    try:
        return int(cell.get("rowId"))
    except (TypeError, ValueError):
        return None


def neighbor(rows: list[dict] | None, index: int | None, step: int) -> int | None:
    """Returns the packet `step` rows from `index` in the grid's order, or None at either end or when it's not there."""
    order = [r.get("index") for r in rows or []]
    if index not in order:
        return None
    at = order.index(index) + step
    return order[at] if 0 <= at < len(order) else None


def register_inspector(
    app, client: ApiClient, prefix: str, session_store: str | None = None, grid: str | None = None
) -> None:
    """Wires a page's inspector: its chips and, with `session_store`, its grid's packet numbers open it.

    A grid's packets come from the capture in `session_store`, a store whose data is `{capture_id, ...}`; its packet
    numbers come from `packet_column(column, prefix)`. With `grid`, the ID of that grid, a click on a row opens the
    popup too, its field labels pick a field, and **Previous**, **Next**, the arrow keys, and the `advance` store move
    through the grid's rows in their shown order, after sorting and filtering.
    """
    ids = inspector_ids(prefix)
    pick = field_pick_type(prefix) if grid else None
    inputs = [Input({"type": chip_type(prefix), "capture": ALL, "index": ALL, "owner": ALL}, "n_clicks")]
    states = []
    if session_store is not None:
        inputs.append(Input(ids["pick"], "data"))
    if grid is not None:
        inputs += [
            Input(grid, "cellClicked"),
            Input(ids["panel"], "n_previous"),
            Input(ids["panel"], "n_next"),
            Input(f"{prefix}-inspector-previous", "n_clicks"),
            Input(f"{prefix}-inspector-next", "n_clicks"),
            Input(ids["advance"], "data"),
        ]
        states += [State(grid, "virtualRowData"), State(ids["current"], "data")]
    if session_store is not None:
        states.append(State(session_store, "data"))

    @app.callback(
        Output(ids["panel"], "open"),
        Output(ids["panel"], "title"),
        Output(ids["panel"], "description"),
        Output(ids["body"], "children"),
        Output(ids["current"], "data"),
        *inputs,
        *states,
        prevent_initial_call=True,
    )
    def inspect(*args):
        nothing = (no_update,) * 5
        trigger = ctx.triggered_id
        values = dict(zip([str(i.component_id) + "." + i.component_property for i in inputs + states], args))
        session = values.get(f"{session_store}.data") if session_store else None
        capture_id = (session or {}).get("capture_id")
        index = None
        if trigger == ids["pick"]:
            index = clicked_packet(values.get(f"{ids['pick']}.data"))
        elif grid is not None and trigger == grid:
            index = clicked_row(values.get(f"{grid}.cellClicked"))
        elif grid is not None and trigger in (
            ids["panel"],
            f"{prefix}-inspector-previous",
            f"{prefix}-inspector-next",
            ids["advance"],
        ):
            current = values.get(f"{ids['current']}.data") or {}
            back = trigger == f"{prefix}-inspector-previous" or (
                trigger == ids["panel"] and ctx.triggered[0]["prop_id"].endswith("n_previous")
            )
            index = neighbor(values.get(f"{grid}.virtualRowData"), current.get("index"), -1 if back else 1)
        elif isinstance(trigger, dict) and ctx.triggered[0]["value"]:
            # A chip that was only rendered, not clicked, reports no clicks.
            return open_packet(client, trigger["capture"], trigger["index"], pick)
        if index is None or capture_id is None:
            return nothing
        return open_packet(client, capture_id, index, pick)
