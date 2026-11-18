"""The app shell: the sidebar, the header with the theme toggle, the shared alert, and the page container."""

import dash
from dash import Input, Output, State, dcc, html

from janett_ai.ui import wizard
from janett_ai.ui.common import icon, page_of

# Sidebar links, in order, under their headings, as in the AI Enabler architecture diagram.
NAV_GROUPS: list[tuple[str, list[tuple[str, str]]]] = [
    (
        "JANETT Module",
        [
            ("Home", "/"),
            ("New check", "/new"),
            ("Captures", "/captures"),
            ("Manual review", "/manual"),
            ("Compare", "/compare"),
        ],
    ),
    ("AI Enabler", [("AI Enabler", "/ai"), ("RAG Knowledge", "/knowledge"), ("Policies", "/policies")]),
]
NAV: list[tuple[str, str]] = [link for _, links in NAV_GROUPS for link in links]
_NAV_ICONS = {
    "/": "home",
    "/new": "new",
    "/captures": "captures",
    "/manual": "manual",
    "/ai": "ai",
    "/compare": "compare",
    "/policies": "skills",
    "/knowledge": "skills",
}

_LINK = (
    "group flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm font-medium transition-colors"
    " focus-visible:outline-2 focus-visible:outline-violet-500"
)
_LINK_IDLE = _LINK + " text-muted hover:bg-raised hover:text-fg"
_LINK_ACTIVE = _LINK + " bg-violet-500/10 text-violet-700 dark:text-violet-300"


def _nav_id(path: str) -> str:
    return "nav-" + (path.strip("/") or "home")


def nav_classes(pathname: str | None) -> list[str]:
    """Returns the class names of the sidebar links, with the open page's link highlighted."""
    page = page_of(pathname)
    return [_LINK_ACTIVE if page_of(path) == page else _LINK_IDLE for _, path in NAV]


def _sidebar() -> html.Aside:
    groups = [
        html.Div(
            [
                html.Div(
                    heading,
                    className="px-2.5 pb-2 text-[11px] font-semibold tracking-wider text-muted uppercase",
                ),
                html.Div(
                    [
                        dcc.Link(
                            [icon(_NAV_ICONS[path]), html.Span(label)],
                            href=path,
                            id=_nav_id(path),
                            className=_LINK_IDLE,
                        )
                        for label, path in links
                    ],
                    className="flex flex-col gap-0.5",
                    role="group",
                    **{"aria-label": heading},
                ),
            ]
        )
        for heading, links in NAV_GROUPS
    ]
    brand = html.Div(
        [
            html.Div(
                icon("ai", "size-4"),
                className="flex size-8 items-center justify-center rounded-lg bg-gradient-to-br from-violet-500"
                " to-violet-700 text-white shadow-sm shadow-violet-900/40",
            ),
            html.Div("Janett AI", className="text-sm font-semibold tracking-tight text-fg"),
        ],
        className="flex items-center gap-2.5 px-2.5 pb-6",
    )
    return html.Aside(
        html.Div(
            [
                brand,
                html.Nav(groups, className="flex flex-col gap-6", **{"aria-label": "Main"}),
            ],
            className="sticky top-0 flex h-screen flex-col px-3 py-5",
        ),
        className="hidden w-60 shrink-0 border-r border-line bg-surface/60 md:block",
    )


def _header() -> html.Header:
    toggle = html.Button(
        [
            html.Span(icon("sun"), className="hidden dark:inline-flex"),
            html.Span(icon("moon"), className="inline-flex dark:hidden"),
        ],
        id="theme-toggle",
        n_clicks=0,
        title="Switch the theme",
        className="inline-flex size-9 items-center justify-center rounded-lg border border-line bg-surface text-muted"
        " shadow-sm transition-colors hover:bg-raised hover:text-fg focus-visible:outline-2 focus-visible:outline-violet-500",
    )
    return html.Header(
        [
            html.Div(
                [
                    html.Span("Janett AI", className="text-muted"),
                    html.Span("/", className="text-muted/50"),
                    html.Span(id="page-title", className="font-medium text-fg"),
                ],
                className="flex items-center gap-2 text-sm",
            ),
            toggle,
        ],
        className="sticky top-0 z-30 flex h-14 items-center justify-between border-b border-line bg-bg/80 px-6"
        " backdrop-blur",
    )


def layout() -> html.Div:
    return html.Div(
        [
            dcc.Location(id="url"),
            dcc.Store(id="theme", storage_type="local"),
            # The New check wizard's state. Session storage keeps it across pages and reloads.
            dcc.Store(id="wizard", storage_type="session"),
            _sidebar(),
            html.Div(
                [
                    _header(),
                    html.Main(
                        [wizard.banner(), html.Div(id="alert"), dash.page_container],
                        className="mx-auto w-full max-w-7xl px-6 py-8",
                    ),
                ],
                className="flex min-w-0 flex-1 flex-col",
            ),
        ],
        className="flex min-h-screen bg-bg font-sans text-fg antialiased",
    )


_TITLES = {page_of(path): label for label, path in NAV}

# Flips the stored theme. The first click from the dark default goes to light.
_TOGGLE = """
function (_clicks, theme) {
    return theme === "light" ? "dark" : "light";
}
"""

# Applies the stored theme to <html>, where the CSS reads it.
_APPLY = """
function (theme) {
    const value = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", value);
    return value === "light" ? "Switch to the dark theme" : "Switch to the light theme";
}
"""


def register(app) -> None:
    @app.callback(
        Output("page-title", "children"),
        *(Output(_nav_id(path), "className") for _, path in NAV),
        Input("url", "pathname"),
    )
    def highlight(pathname):
        return _TITLES.get(page_of(pathname), "Page not found"), *nav_classes(pathname)

    app.clientside_callback(
        _TOGGLE,
        Output("theme", "data"),
        Input("theme-toggle", "n_clicks"),
        State("theme", "data"),
        prevent_initial_call=True,
    )
    app.clientside_callback(_APPLY, Output("theme-toggle", "title"), Input("theme", "data"))
    # The shared alert sits outside the page container, so a page change clears it. It runs in the browser,
    # before the new page's callbacks can set a fresh alert.
    app.clientside_callback(
        "function (_pathname) { return null; }",
        Output("alert", "children", allow_duplicate=True),
        Input("url", "pathname"),
        prevent_initial_call=True,
    )
    wizard.register_banner(app)
