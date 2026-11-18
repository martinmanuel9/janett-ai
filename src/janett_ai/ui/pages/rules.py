"""The Rules page: every rule as a plain sentence, grouped by requirement, with filters and a search box.

The layout renders the rules when the page opens. The filters, the search box, and each rule action re-render them.
"""

from dash import ALL, MATCH, Input, Output, State, ctx, dcc, html, no_update

from janett_ai.ui.citations import citation_panel, register_citations
from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import LABEL, _clicked, _guarded, _render
from janett_ai.ui.pages import rules_views
from janett_ai.ui.pages.rules_views import STATUSES, rule_json, rules_view

_DROPDOWN = "jn-dropdown"
_SEARCH = (
    "h-9 w-full rounded-lg border border-line bg-bg px-3 text-sm text-fg placeholder:text-muted"
    " focus-visible:outline-2 focus-visible:outline-violet-500"
)


# Callback bodies


def render(
    client: ApiClient,
    use_case: str | None = None,
    status: str | None = None,
    search: str | None = None,
    protocol: str | None = None,
):
    """Renders the filtered rules into `(body, alert)`."""
    return _render(lambda: rules_view(client.requirements(), client.rules(), use_case, status, search, protocol))


def use_case_choices(requirements: list[dict], protocol: str | None, current: str | None) -> tuple[list[dict], str]:
    """Returns the requirement filter's `(options, value)` for a protocol.

    The options are the protocol's requirements, or every requirement for `ALL`. A chosen requirement of another protocol
    falls back to `ALL`, so the filters never combine into an empty page.
    """
    shown = [
        r
        for r in requirements
        if not protocol or protocol == rules_views.ALL or (r.get("protocol") or "dis") == protocol
    ]
    options = [{"label": "All requirements", "value": rules_views.ALL}] + [
        {"label": f"{r['id']}  {r['title']}", "value": r["id"]} for r in shown
    ]
    value = current if any(o["value"] == current for o in options) else rules_views.ALL
    return options, value


def draft_rules(client: ApiClient, requirement_id: str) -> html.Div | None:
    _, alert = _guarded(lambda: client.draft(requirement_id))
    return alert


def rule_action(client: ApiClient, action: str, rule_id: str, version: int) -> html.Div | None:
    """Marks a rule version reviewed, approves it, or retires it."""
    call = {"review": client.review, "approve": client.approve, "retire": client.retire}[action]
    _, alert = _guarded(lambda: call(rule_id, version))
    return alert


def toggle_json(client: ApiClient, rule_id: str, version: int, clicks: int):
    """Returns `(body, button label)`: the rule's JSON after an odd number of clicks, nothing after an even one."""
    if not clicks or clicks % 2 == 0:
        return None, "Show JSON"
    rules, alert = _guarded(client.rules)
    if alert is not None:
        return alert, "Show JSON"
    rule = next((r for r in rules if r["id"] == rule_id and r["version"] == version), None)
    if rule is None:
        return html.P(f"Rule {rule_id} v{version} no longer exists.", className="mt-3 text-xs text-muted"), "Hide JSON"
    return rule_json(rule), "Hide JSON"


# Layout


def _labeled(label: str, control) -> html.Div:
    return html.Div([html.Label(label, className=LABEL), control], className="min-w-0")


def _filters(requirements: list[dict]) -> html.Div:
    use_cases, _ = use_case_choices(requirements, rules_views.ALL, rules_views.ALL)
    statuses = [
        {"label": "Current (not retired)", "value": rules_views.CURRENT},
        {"label": "All statuses", "value": rules_views.ALL},
        *({"label": s.capitalize(), "value": s} for s in STATUSES),
    ]
    protocols = [
        {"label": "All protocols", "value": rules_views.ALL},
        {"label": "DIS", "value": "dis"},
        {"label": "IPv6", "value": "ipv6"},
    ]
    return html.Div(
        [
            _labeled(
                "Protocol",
                dcc.Dropdown(
                    id="rules-protocol", options=protocols, value=rules_views.ALL, clearable=False, className=_DROPDOWN
                ),
            ),
            _labeled(
                "Requirement (use case)",
                dcc.Dropdown(
                    id="rules-use-case", options=use_cases, value=rules_views.ALL, clearable=False, className=_DROPDOWN
                ),
            ),
            _labeled(
                "Status",
                dcc.Dropdown(
                    id="rules-status", options=statuses, value=rules_views.CURRENT, clearable=False, className=_DROPDOWN
                ),
            ),
            _labeled(
                "Search",
                dcc.Input(
                    id="rules-search",
                    type="search",
                    value="",
                    debounce=0.3,
                    placeholder="Search by ID, title, or sentence",
                    className=_SEARCH,
                ),
            ),
        ],
        className="grid gap-4 sm:grid-cols-2 lg:grid-cols-[minmax(0,0.6fr)_minmax(0,1.3fr)_minmax(0,0.8fr)_minmax(0,1.2fr)]",
    )


def layout(client: ApiClient, **_query) -> html.Div:
    requirements, req_alert = _guarded(client.requirements)
    rules, rules_alert = _guarded(client.rules)
    alerts = [a for a in (req_alert, rules_alert) if a is not None]
    # The same defaults as the filter controls below, so the first paint matches what the callback renders next.
    body = (
        rules_view(requirements or [], rules or [], rules_views.ALL, rules_views.CURRENT, "", rules_views.ALL)
        if not alerts
        else html.Div()
    )
    return html.Div(
        [
            *alerts,
            html.Div(
                [
                    html.H2("Rules", className="text-xl font-semibold tracking-tight text-fg"),
                    html.P(
                        "The rules that decide verdicts, in plain language and grouped by requirement."
                        " Code runs only the approved ones.",
                        className="mt-1 max-w-2xl text-sm text-muted",
                    ),
                ]
            ),
            _filters(requirements or []),
            html.Div(body, id="rules-body"),
            citation_panel("rules-cite"),
            dcc.Store(id="rules-refresh", data=0),
            # Only what the requirement filter needs, so the page carries no rule fields.
            dcc.Store(
                id="rules-requirements",
                data=[{k: r.get(k) for k in ("id", "title", "protocol")} for r in requirements or []],
            ),
        ],
        className="flex flex-col gap-6",
    )


# Wiring


def register(app, client: ApiClient) -> None:
    register_citations(app, client, "rules-cite")

    @app.callback(
        Output("rules-body", "children"),
        Output("alert", "children", allow_duplicate=True),
        Input("rules-refresh", "data"),
        Input("rules-protocol", "value"),
        Input("rules-use-case", "value"),
        Input("rules-status", "value"),
        Input("rules-search", "value"),
        prevent_initial_call=True,
    )
    def rules_body(_refresh, protocol, use_case, status, search):
        return render(client, use_case, status, search, protocol)

    @app.callback(
        Output("rules-use-case", "options"),
        Output("rules-use-case", "value"),
        Input("rules-protocol", "value"),
        State("rules-use-case", "value"),
        State("rules-requirements", "data"),
        prevent_initial_call=True,
    )
    def narrow_use_cases(protocol, current, requirements):
        options, value = use_case_choices(requirements or [], protocol, current)
        return options, (no_update if value == current else value)

    @app.callback(
        Output("rules-refresh", "data"),
        Output("alert", "children", allow_duplicate=True),
        Input({"type": "draft", "req": ALL}, "n_clicks"),
        Input({"type": "rule-act", "action": ALL, "rule": ALL, "version": ALL}, "n_clicks"),
        State("rules-refresh", "data"),
        prevent_initial_call=True,
    )
    def rule_actions(_drafts, _acts, refresh):
        trigger = ctx.triggered_id
        if not (isinstance(trigger, dict) and _clicked()):
            return no_update, no_update
        if trigger["type"] == "draft":
            alert = draft_rules(client, trigger["req"])
        else:
            alert = rule_action(client, trigger["action"], trigger["rule"], trigger["version"])
        return refresh + 1, alert

    @app.callback(
        Output({"type": "rule-json-body", "rule": MATCH, "version": MATCH}, "children"),
        Output({"type": "rule-json", "rule": MATCH, "version": MATCH}, "children"),
        Input({"type": "rule-json", "rule": MATCH, "version": MATCH}, "n_clicks"),
        prevent_initial_call=True,
    )
    def show_json(clicks):
        ident = ctx.triggered_id
        return toggle_json(client, ident["rule"], ident["version"], clicks)
