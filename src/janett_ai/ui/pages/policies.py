"""The Policies page: the Skills and Rules pages as two tabs.

The `tab` query parameter picks the tab (`skills` is the default). Each tab is the page it was before the merge, with
its callbacks unchanged. `/skills` and `/rules` redirect here.
"""

from urllib.parse import parse_qsl, urlencode

from dash import dcc, html

from janett_ai.ui.client import ApiClient
from janett_ai.ui.pages import rules, skills

TABS = (("skills", "Skills"), ("rules", "Rules"))
_OLD_PATHS = {"/skills": "skills", "/rules": "rules"}

_TAB = (
    "rounded-lg px-3 py-1.5 text-sm font-medium transition-colors focus-visible:outline-2"
    " focus-visible:outline-violet-500"
)
_TAB_IDLE = _TAB + " text-muted hover:bg-raised hover:text-fg"
_TAB_ACTIVE = _TAB + " bg-violet-500/10 text-violet-700 dark:text-violet-300"


def redirect_target(path: str, query_string: str) -> str | None:
    """Returns where an old `/skills` or `/rules` URL now lives, keeping its other query parameters, or None."""
    tab = _OLD_PATHS.get(path.rstrip("/"))
    if tab is None:
        return None
    rest = [(k, v) for k, v in parse_qsl(query_string, keep_blank_values=True) if k != "tab"]
    return "/policies?" + urlencode([("tab", tab), *rest])


def layout(client: ApiClient, tab: str | None = None, **query) -> html.Div:
    active = tab if tab in dict(TABS) else TABS[0][0]
    tabs = html.Nav(
        [
            dcc.Link(
                label,
                href=f"/policies?tab={key}",
                id=f"policies-tab-{key}",
                className=_TAB_ACTIVE if key == active else _TAB_IDLE,
            )
            for key, label in TABS
        ],
        className="flex gap-1",
        **{"aria-label": "Policies"},
    )
    body = rules.layout(client, **query) if active == "rules" else skills.layout(client, **query)
    return html.Div(
        [
            html.Div(
                [
                    html.H1("Policies", className="text-2xl font-semibold tracking-tight text-fg"),
                    html.P(
                        "What the controller may do: the skills that brief the agent and the rules that decide verdicts.",
                        className="mt-1 max-w-2xl text-sm text-muted",
                    ),
                ]
            ),
            tabs,
            body,
        ],
        className="flex flex-col gap-6",
    )
