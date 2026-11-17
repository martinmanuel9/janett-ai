"""The Captures page: upload a pcap, generate a demo capture, and see every capture as a card.

The cards load when the page opens. An upload or a generate re-renders them.
"""

import base64

from dash import Input, Output, State, ctx, dcc, html, no_update

from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import CARD, SECTION_HINT, SECTION_TITLE, _clicked, _guarded, _render, icon
from janett_ai.ui.pages import captures_views
from janett_ai.ui.pages.new_check import FAULTS
from janett_ui import ShimmerButton

_DROP_ZONE = (
    "jn-drop flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed"
    " border-line bg-raised/40 px-4 py-8 text-center transition-colors hover:border-violet-500/60 hover:bg-raised"
)


# Callback bodies


def upload_capture(client: ApiClient, contents: str, filename: str) -> tuple[int | None, html.Div | None]:
    """Uploads a pcap that Dash's `Upload` delivered as a data URL."""
    data = base64.b64decode(contents.split(",", 1)[1])
    result, alert = _guarded(lambda: client.upload(filename, data))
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
            html.P("A DIS network recording in pcap format.", className=SECTION_HINT),
            dcc.Upload(
                html.Div(
                    [
                        icon("arrow", "size-5 -rotate-90 text-muted"),
                        html.P("Drop a pcap here, or select a file", className="text-sm font-medium text-fg"),
                        html.P(".pcap or .cap", className="text-xs text-muted"),
                    ],
                    className="flex flex-col items-center gap-1",
                ),
                id="upload",
                accept=".pcap,.cap",
                className=_DROP_ZONE + " mt-4",
            ),
        ],
        className=f"{CARD} p-5",
    )


def _generate_card() -> html.Section:
    return html.Section(
        [
            html.H2("Generate a demo capture", className=SECTION_TITLE),
            html.P("Choose the faults to plant. A capture with none is clean.", className=SECTION_HINT),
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
                        "Upload a DIS network capture, or generate a demo capture with planted faults.",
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
        prevent_initial_call=True,
    )
    def capture_actions(contents, _generate, filename, faults):
        trigger = ctx.triggered_id
        if trigger == "upload" and contents:
            _, alert = upload_capture(client, contents, filename or "upload.pcap")
        elif trigger == "generate" and _clicked():
            _, alert = generate_capture(client, faults or [])
        else:
            return no_update, no_update
        # Renders the cards here rather than through a store: a page's first render waits on every callback
        # that writes a store it reads, and this one returns nothing until you act.
        body, render_alert = render_captures(client)
        return body, alert or (None if render_alert is no_update else render_alert)

    @app.callback(
        Output("captures-table", "children"),
        Output("alert", "children", allow_duplicate=True),
        # Fires when the page mounts, so the cards load every time the page opens.
        Input("captures-table", "id"),
        prevent_initial_call="initial_duplicate",
    )
    def captures_body(_id):
        return render_captures(client)
