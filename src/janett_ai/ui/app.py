"""The Dash UI. It holds no logic: every view is built from API responses.

Each page module in `janett_ai.ui.pages` holds its layout and callbacks. Callback bodies are plain functions that
take an `ApiClient`, so tests call them directly. `create_dash` registers the pages.
"""

import dash
import flask
from dash import Dash, Input, Output, no_update

from janett_ai.ui import shell
from janett_ai.ui.client import ApiClient
from janett_ai.ui.pages import ai, captures, compare, home, knowledge, manual, new_check, policies, rules, skills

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
    dash.register_page("ai", path="/ai", name="AI Enabler", title="AI Enabler · Janett AI", layout=ai_layout)
    dash.register_page(
        "runs", path_template="/runs/<run_id>", name="AI Enabler", title="Agent run · Janett AI", layout=ai_layout
    )

    for module, name, page_layout in (
        ("captures", "Captures", captures.layout),
        ("manual", "Manual review", lambda **query: manual.page_layout(client, **query)),
        ("compare", "Compare", lambda **query: compare.page_layout(client, **query)),
        ("policies", "Policies", lambda **query: policies.layout(client, **query)),
        ("knowledge", "RAG Knowledge", lambda **query: knowledge.layout(client, **query)),
    ):
        dash.register_page(module, path=f"/{module}", name=name, title=f"{name} · Janett AI", layout=page_layout)
    app.layout = shell.layout

    @app.server.before_request
    def redirect_old_policy_urls():
        target = policies.redirect_target(flask.request.path, flask.request.query_string.decode())
        return flask.redirect(target, 302) if target else None

    shell.register(app)
    home.register(app, client)
    new_check.register(app, client)
    manual.register(app, client)
    rules.register(app, client)
    ai.register(app, client)
    skills.register(app, client)
    knowledge.register(app, client)
    captures.register(app, client)
    compare.register(app, client)

    @app.callback(
        Output("alert", "children", allow_duplicate=True), Input("alert-dismiss", "n_clicks"), prevent_initial_call=True
    )
    def dismiss(clicks):
        return None if clicks else no_update

    return app
