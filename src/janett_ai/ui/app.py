"""The Dash UI. It holds no logic: every view is built from API responses.

Each callback body is a plain module function that takes an `ApiClient`, so tests call it directly.
`create_dash` wires them to Dash.
"""

import base64

import dash
from dash import Dash, Input, Output, State, ctx, dcc, html, no_update

from janett_ai.ui import shell, skills
from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import _CELL, _MUTED, _clicked, _field, _guarded, _render
from janett_ai.ui.pages import ai, compare, home, manual, new_check, rules

FAULTS = list(new_check.FAULTS)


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


def render_captures(client: ApiClient):
    return _render(lambda: captures_view(client))


# Views


def captures_view(client: ApiClient) -> html.Div:
    captures = client.captures()
    if not captures:
        return html.P("No captures yet. Upload a pcap or generate a demo capture.", style=_MUTED)
    header = html.Tr([html.Th(h, style=_CELL) for h in ("ID", "Name", "Created", "Size (bytes)")])
    rows = [
        html.Tr(
            [
                html.Td(c["id"], style=_CELL),
                html.Td(c["name"] + (" (planted faults)" if c["has_planted"] else ""), style=_CELL),
                html.Td(c["created"], style=_CELL),
                html.Td(c["size"], style=_CELL),
            ]
        )
        for c in captures
    ]
    return html.Table([html.Thead(header), html.Tbody(rows)])


# Wiring


def _legacy_page(title: str, description: str, body) -> html.Div:
    """Wraps a screen that keeps its slice 2 controls in the new page frame."""
    return html.Div(
        [
            html.H1(title, className="text-2xl font-semibold tracking-tight text-fg"),
            html.P(description, className="mt-1 text-sm text-muted"),
            html.Div(body, className="jn-legacy mt-6"),
        ]
    )


def captures_layout(**_query) -> html.Div:
    return _legacy_page(
        "Captures",
        "Upload a DIS network capture, or generate a demo capture with planted faults.",
        [
            dcc.Upload(html.Button("Upload a pcap"), id="upload", accept=".pcap,.cap", style={"margin": "8px 0"}),
            _field(
                "Generate a demo capture with these faults",
                dcc.Checklist(id="faults", options=FAULTS, value=[], inline=True, labelStyle={"marginRight": "16px"}),
            ),
            html.Button("Generate capture", id="generate", n_clicks=0),
            html.H3("Captures"),
            html.Div(id="captures-table"),
        ],
    )


def skills_layout(**_query) -> html.Div:
    return _legacy_page("Skills", "The reviewed instruction sheets that brief the agent.", skills.layout())


# Applies the stored theme before the first paint, so a light-theme reload doesn't flash dark. Dash's local
# `dcc.Store` keeps its value as JSON under the store's ID.
_THEME_SCRIPT = """<script>
try {
  if (JSON.parse(localStorage.getItem("theme")) === "light") {
    document.documentElement.setAttribute("data-theme", "light");
  }
} catch (e) {}
</script>"""


class _Dash(Dash):
    """Dash with the dev tools' version check off, so debug mode makes no browser call to plotly.com."""

    def enable_dev_tools(self, *args, **kwargs) -> bool:
        debug = super().enable_dev_tools(*args, **kwargs)
        self._dev_tools["disable_version_check"] = True
        return debug


def create_dash(client: ApiClient) -> Dash:
    app = _Dash(__name__, use_pages=True, pages_folder="", suppress_callback_exceptions=True, title="Janett AI")
    app.index_string = app.index_string.replace("{%css%}", _THEME_SCRIPT + "\n        {%css%}", 1)

    def ai_layout(run_id: str | None = None, **query):
        return ai.layout(client, run_id, **query)

    dash.register_page(
        "home", path="/", name="Home", title="Janett AI", layout=lambda **query: home.layout(client, **query)
    )
    dash.register_page(
        "new",
        path="/new",
        name="New check",
        title="New check · Janett AI",
        layout=lambda **q: new_check.layout(client, **q),
    )
    dash.register_page("ai", path="/ai", name="AI analysis", title="AI analysis · Janett AI", layout=ai_layout)
    dash.register_page(
        "runs", path_template="/runs/<run_id>", name="AI analysis", title="Agent run · Janett AI", layout=ai_layout
    )

    for module, name, page_layout in (
        ("captures", "Captures", captures_layout),
        ("manual", "Manual review", lambda **query: manual.page_layout(client, **query)),
        ("compare", "Compare", lambda **query: compare.page_layout(client, **query)),
        ("skills", "Skills", skills_layout),
        ("rules", "Rules", lambda **query: rules.layout(client, **query)),
    ):
        dash.register_page(module, path=f"/{module}", name=name, title=f"{name} · Janett AI", layout=page_layout)
    app.layout = shell.layout

    shell.register(app)
    home.register(app, client)
    new_check.register(app, client)
    manual.register(app, client)
    rules.register(app, client)
    ai.register(app, client)
    skills.register(app, client)
    compare.register(app, client)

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
        # Renders the table here rather than through a store: a page's first render waits on every callback
        # that writes a store it reads, and this one returns nothing until you act.
        body, render_alert = render_captures(client)
        return body, alert or (None if render_alert is no_update else render_alert)

    @app.callback(
        Output("captures-table", "children"),
        Output("alert", "children", allow_duplicate=True),
        # Fires when the page mounts, so the table loads every time the page opens.
        Input("captures-table", "id"),
        prevent_initial_call="initial_duplicate",
    )
    def captures_body(_id):
        return render_captures(client)

    @app.callback(
        Output("alert", "children", allow_duplicate=True), Input("alert-dismiss", "n_clicks"), prevent_initial_call=True
    )
    def dismiss(clicks):
        return None if clicks else no_update

    return app
