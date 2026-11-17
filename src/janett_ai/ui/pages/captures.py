"""The Captures page: upload a capture, generate a demo capture, and see every capture as a card.

An upload is DIS or IPv6; only an IPv6 upload may be a CSV in the notebook's format. The cards load when the page
opens. An upload or a generate re-renders them.
"""

import base64

from dash import Input, Output, State, ctx, dcc, html, no_update

from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import CARD, SECTION_HINT, SECTION_TITLE, _clicked, _guarded, _render, error_alert, icon
from janett_ai.ui.pages import captures_views
from janett_ai.ui.pages.new_check import FAULTS
from janett_ui import ShimmerButton

_DROP_ZONE = (
    "jn-drop flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed"
    " border-line bg-raised/40 px-4 py-8 text-center transition-colors hover:border-violet-500/60 hover:bg-raised"
)


CSV_IS_IPV6 = "Only an IPv6 capture can be a CSV. Choose IPv6, and then upload the file again."
_ACCEPT = {"dis": ".pcap,.cap", "ipv6": ".pcap,.cap,.csv"}
_FORMATS = {"dis": ".pcap or .cap", "ipv6": ".pcap, .cap, or a notebook .csv"}


# Callback bodies


def upload_accept(protocol: str | None) -> str:
    """Returns the file types that an upload of `protocol` accepts. Only IPv6 takes a CSV."""
    return _ACCEPT["ipv6" if protocol == "ipv6" else "dis"]


def upload_capture(
    client: ApiClient, contents: str, filename: str, protocol: str | None = "dis"
) -> tuple[int | None, html.Div | None]:
    """Uploads a capture that Dash's `Upload` delivered as a data URL. A CSV must be an IPv6 upload."""
    protocol = "ipv6" if protocol == "ipv6" else "dis"
    if filename.lower().endswith(".csv") and protocol != "ipv6":
        return None, error_alert(CSV_IS_IPV6)
    data = base64.b64decode(contents.split(",", 1)[1])
    result, alert = _guarded(lambda: client.upload(filename, data, protocol))
    return (result["id"] if result else None), alert


def generate_capture(client: ApiClient, faults: list[str]) -> tuple[int | None, html.Div | None]:
    """Generates a demo capture with the chosen faults."""
    result, alert = _guarded(lambda: client.generate(faults))
    return (result["id"] if result else None), alert


def captures_view(client: ApiClient) -> html.Div:
    return captures_views.captures_view(client.captures())


def render_captures(client: ApiClient):
    return _render(lambda: captures_view(client))


# Layout


def _upload_card() -> html.Section:
    return html.Section(
        [
            html.H2("Upload a capture", className=SECTION_TITLE),
            html.P(
                "A DIS or IPv6 network recording in pcap format. An IPv6 capture can also be a CSV in the notebook's"
                " format.",
                className=SECTION_HINT,
            ),
            html.Div(
                [
                    html.Span("Protocol", id="upload-protocol-label", className="text-xs font-medium text-muted"),
                    html.Div(
                        dcc.RadioItems(
                            id="upload-protocol",
                            options=[{"label": "DIS", "value": "dis"}, {"label": "IPv6", "value": "ipv6"}],
                            value="dis",
                            className="jn-chips flex gap-2",
                        ),
                        role="radiogroup",
                        **{"aria-labelledby": "upload-protocol-label"},
                    ),
                ],
                className="mt-4 flex items-center gap-3",
            ),
            dcc.Upload(
                html.Div(
                    [
                        icon("arrow", "size-5 -rotate-90 text-muted"),
                        html.P("Drop a capture here, or select a file", className="text-sm font-medium text-fg"),
                        html.P(_FORMATS["dis"], id="upload-formats", className="text-xs text-muted"),
                    ],
                    className="flex flex-col items-center gap-1",
                ),
                id="upload",
                accept=upload_accept("dis"),
                className=_DROP_ZONE + " mt-4",
            ),
        ],
        className=f"{CARD} p-5",
    )


def _generate_card() -> html.Section:
    return html.Section(
        [
            html.H2("Generate a demo capture", className=SECTION_TITLE),
            html.P("Choose the DIS faults to plant. A capture with none is clean.", className=SECTION_HINT),
            dcc.Checklist(
                id="faults",
                options=[{"label": label, "value": key} for key, label in FAULTS.items()],
                value=[],
                className="jn-chips mt-4 flex flex-wrap gap-2",
            ),
            html.Div(
                ShimmerButton("Generate capture", id="generate", n_clicks=0, className="px-5 py-2"), className="mt-5"
            ),
        ],
        className=f"{CARD} p-5",
    )


def layout(**_query) -> html.Div:
    return html.Div(
        [
            html.Div(
                [
                    html.H1("Captures", className="text-2xl font-semibold tracking-tight text-fg"),
                    html.P(
                        "Upload a DIS or IPv6 network capture, or generate a DIS demo capture with planted faults.",
                        className="mt-1 max-w-2xl text-sm text-muted",
                    ),
                ]
            ),
            html.Div(
                [_upload_card(), _generate_card()], className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]"
            ),
            html.Div(id="captures-table"),
        ],
        className="flex flex-col gap-6",
    )


# Wiring


def register(app, client: ApiClient) -> None:
    @app.callback(
        Output("captures-table", "children", allow_duplicate=True),
        Output("alert", "children"),
        Input("upload", "contents"),
        Input("generate", "n_clicks"),
        State("upload", "filename"),
        State("faults", "value"),
        State("upload-protocol", "value"),
        prevent_initial_call=True,
    )
    def capture_actions(contents, _generate, filename, faults, protocol):
        trigger = ctx.triggered_id
        if trigger == "upload" and contents:
            _, alert = upload_capture(client, contents, filename or "upload.pcap", protocol)
        elif trigger == "generate" and _clicked():
            _, alert = generate_capture(client, faults or [])
        else:
            return no_update, no_update
        # Renders the cards here rather than through a store: a page's first render waits on every callback
        # that writes a store it reads, and this one returns nothing until you act.
        body, render_alert = render_captures(client)
        return body, alert or (None if render_alert is no_update else render_alert)

    @app.callback(
        Output("upload", "accept"),
        Output("upload-formats", "children"),
        Input("upload-protocol", "value"),
        prevent_initial_call=True,
    )
    def upload_types(protocol):
        return upload_accept(protocol), _FORMATS["ipv6" if protocol == "ipv6" else "dis"]

    @app.callback(
        Output("captures-table", "children"),
        Output("alert", "children", allow_duplicate=True),
        # Fires when the page mounts, so the cards load every time the page opens.
        Input("captures-table", "id"),
        prevent_initial_call="initial_duplicate",
    )
    def captures_body(_id):
        return render_captures(client)
