"""The Home page: the hello-world library, a way to start a new check, and what happened lately.

Each requirement's hello-world card generates a small capture with one planted fault, then opens the new-check wizard
on that capture, so a newcomer sees a check end to end in one click. The IPv6 **Notebook example** card instead holds
10 labeled packets from the notebook, scored against their labels. A **DIS / IPv6** switch picks which protocol's
cards show. It remembers your choice for the session, and a `?protocol=` query value overrides it.
"""

import re
from urllib.parse import urlencode

from dash import ALL, Input, Output, State, ctx, dcc, html, no_update

from janett_ai.ui import narrate
from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import BUTTON_PRIMARY, _clicked, _guarded, actor_badge, icon
from janett_ai.ui.pages.ai_views import _STATUS_DOT, RULE_STATUS_CLASSES, empty_note
from janett_ui import BentoCard, BentoGrid, NumberTicker, ShimmerButton, WorkflowCanvas

RECENT = 5
COMING_LATER = "Coming later"
NO_CAPTURES = "No captures yet. Try a hello world, or start a new check."
NO_RUNS = "No agent runs yet. Run the agent from a new check or from AI Enabler."
NO_SKILLS = "No skills yet."
SCORE_FAILED = "Couldn't load this run's score."

PROTOCOLS = {"dis": "DIS", "ipv6": "IPv6"}
# The notebook's labeled demo: a hello world for every IPv6 requirement at once.
NOTEBOOK = "notebook-example"
NOTEBOOK_TITLE = "Notebook example"
NOTEBOOK_TEXT = "10 labeled packets from the AI-Enabled JANETT IPv6 notebook"
NOTEBOOK_SCORING = "Scored against the packets' labels, not a planted fault."
HELLO_HINT = (
    "Each requirement's hello world generates a small capture with one planted fault. The notebook example holds"
    " labeled packets from the notebook instead, scored against their labels. Try one to run a check on it."
)
_HELLO_GRID = "mt-4 md:grid-cols-2 xl:grid-cols-4"

# Every requirement shows these packet fields for context; a card lists only the fields that it checks.
_CONTEXT_FIELDS = {"index", "src"}
_CHIP = "inline-flex items-center rounded-md border border-line bg-raised/60 px-1.5 py-0.5 text-xs text-fg"
_ROW = (
    "flex items-center gap-3 rounded-lg px-2 py-2 -mx-2 transition-colors hover:bg-raised"
    " focus-visible:outline-2 focus-visible:outline-violet-500"
)
_SKILL_ROW = (
    "-mx-2 block rounded-lg px-2 py-2 transition-colors hover:bg-raised"
    " focus-visible:outline-2 focus-visible:outline-violet-500"
)
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


def first_sentence(text: str) -> str:
    """Returns the first sentence of `text`. A period inside a number, as in 1278.1, doesn't end it."""
    match = _SENTENCE_END.search(text)
    return text[: match.end()] if match else text


def wizard_url(capture_id: int, requirement_id: str) -> str:
    """Returns the URL that opens the new-check wizard on a hello-world capture.

    A requirement's hello world opens at the mode step. The notebook example covers every IPv6 requirement, so it opens
    at the requirement step, for you to pick one.
    """
    if requirement_id == NOTEBOOK:
        return "/new?" + urlencode({"capture": capture_id, "step": "usecase"})
    return "/new?" + urlencode({"capture": capture_id, "usecase": requirement_id, "step": "mode", "source": "hello"})


def chosen_protocol(value: str | None) -> str:
    """Reads a protocol from the query string or the switch: "ipv6", or "dis" for anything else."""
    return "ipv6" if value == "ipv6" else "dis"


def protocol_classes(protocol: str | None) -> tuple[str, str]:
    """Returns the classes of the DIS and IPv6 hello-world groups: the chosen protocol's shows, the other hides."""
    ipv6 = chosen_protocol(protocol) == "ipv6"
    return ("hidden" if ipv6 else ""), ("" if ipv6 else "hidden")


# Callback bodies


def try_hello_world(client: ApiClient, requirement_id: str):
    """Generates the requirement's hello-world capture and returns `(wizard URL, None)`, or `(no_update, alert)`."""
    capture, alert = _guarded(lambda: client.hello_world(requirement_id))
    if alert is not None:
        return no_update, alert
    return wizard_url(capture["id"], requirement_id), None


def navigate(client: ApiClient, trigger, protocol: str | None = "dis"):
    """Handles **New check** and **Try it**. Returns `(href, alert, wizard)`.

    Both start a new check, so they clear the wizard store: an abandoned guided check's banner doesn't come back.
    **New check** opens the wizard on the switch's protocol.
    """
    if trigger == "home-new":
        return ("/new?protocol=ipv6" if chosen_protocol(protocol) == "ipv6" else "/new"), None, None
    href, alert = try_hello_world(client, trigger["req"])
    return href, alert, (no_update if alert is not None else None)


# Views


def _hello_card(requirement: dict) -> BentoCard:
    fields = [f for f in requirement.get("fields") or [] if f not in _CONTEXT_FIELDS]
    checks = html.Div(
        [
            html.Div("Checks", className="mb-1.5 text-[11px] font-semibold tracking-wider text-muted uppercase"),
            html.Div(
                [html.Span(narrate.FIELD_LABELS.get(f, f), className=_CHIP) for f in fields],
                className="flex flex-wrap gap-1.5",
            ),
        ]
    )
    if requirement.get("hello_world"):
        action = html.Button(
            ["Try it", icon("arrow", "size-3.5")],
            id={"type": "hello-try", "req": requirement["id"]},
            n_clicks=0,
            className=BUTTON_PRIMARY,
        )
    else:
        action = html.Span(
            COMING_LATER,
            title="This requirement has no hello world yet.",
            className="inline-flex items-center rounded-full border border-dashed border-zinc-500/60 px-2.5 py-1"
            " text-xs font-medium text-muted",
        )
    return BentoCard(
        html.Div([checks, html.Div(action, className="mt-4")]),
        id=f"hello-{requirement['id']}",
        name=requirement["title"],
        eyebrow=requirement["id"],
        description=first_sentence(requirement.get("text") or ""),
    )


def _notebook_card() -> BentoCard:
    checks = html.Div(
        [
            html.Div("Checks", className="mb-1.5 text-[11px] font-semibold tracking-wider text-muted uppercase"),
            html.Span("Every IPv6 requirement", className=_CHIP),
        ]
    )
    action = html.Button(
        ["Try it", icon("arrow", "size-3.5")],
        id={"type": "hello-try", "req": NOTEBOOK},
        n_clicks=0,
        className=BUTTON_PRIMARY,
    )
    scoring = html.P(NOTEBOOK_SCORING, className="mt-3 text-xs text-muted")
    return BentoCard(
        html.Div([checks, scoring, html.Div(action, className="mt-4")]),
        id=f"hello-{NOTEBOOK}",
        name=NOTEBOOK_TITLE,
        eyebrow="Notebook",
        description=NOTEBOOK_TEXT,
    )


def _hello_grids(requirements: list[dict], protocol: str) -> list[html.Div]:
    """Builds one hello-world group per protocol. Only the chosen protocol's group shows."""
    classes = dict(zip(PROTOCOLS, protocol_classes(protocol), strict=True))
    groups = []
    for key in PROTOCOLS:
        cards = [_hello_card(r) for r in requirements if (r.get("protocol") or "dis") == key]
        if key == "ipv6":
            cards.append(_notebook_card())
        groups.append(html.Div(BentoGrid(cards, className=_HELLO_GRID), id=f"home-hello-{key}", className=classes[key]))
    return groups


def _protocol_switch(protocol: str, from_query: bool) -> html.Div:
    """Builds the switch. It remembers your choice for the session, except on a page opened with `?protocol=`.

    Dash replays a remembered choice whenever the rendered value equals the value it first had, so `?protocol=dis`
    would lose to a remembered IPv6. A page opened from the query string doesn't persist, so the query always wins
    and the remembered choice comes back on a plain visit.
    """
    return html.Div(
        [
            html.Span("Protocol", id="home-protocol-label", className="text-xs font-medium text-muted"),
            html.Div(
                dcc.RadioItems(
                    id="home-protocol",
                    options=[{"label": label, "value": key} for key, label in PROTOCOLS.items()],
                    value=protocol,
                    persistence=not from_query,
                    persistence_type="session",
                    className="jn-chips flex gap-2",
                ),
                role="radiogroup",
                **{"aria-labelledby": "home-protocol-label"},
            ),
        ],
        className="mt-4 flex items-center gap-3",
    )


def _list(rows: list, empty: str) -> html.Div:
    return html.Div(rows or empty_note(empty), className="flex flex-col")


def _captures_card(captures: list[dict]) -> BentoCard:
    newest = sorted(captures, key=lambda c: c["id"], reverse=True)[:RECENT]
    rows = [
        dcc.Link(
            [
                html.Span(str(c["id"]), className="w-6 shrink-0 font-mono text-xs text-muted"),
                html.Div(
                    [
                        html.Div(c["name"], title=c["name"], className="truncate text-sm text-fg"),
                        html.Div(str(c.get("created") or "")[:16], className="font-mono text-xs text-muted"),
                    ],
                    className="min-w-0 flex-1",
                ),
            ],
            href=f"/compare?capture={c['id']}",
            className=_ROW,
        )
        for c in newest
    ]
    return BentoCard(
        _list(rows, NO_CAPTURES),
        name="Recent captures",
        description="Open one to compare manual review, the agent, and the rules.",
        href="/captures",
        cta="All captures",
    )


def _recall(client: ApiClient, run: dict) -> tuple[int | None, str]:
    """Returns a run's recall in percent, or None, with a tooltip that says what the number means or why it's missing."""
    if run.get("status") != "done":
        return None, "Only a finished run has a score."
    full, alert = _guarded(lambda: client.agent_run(run["id"]))
    if alert is not None:
        return None, SCORE_FAILED
    # A labeled capture scores the run under one row that spans every IPv6 requirement.
    wanted = (run["requirement_id"], narrate.LABELS_REQUIREMENT)
    row = next((s for s in full.get("score") or [] if s.get("requirement") in wanted), None)
    if row is None or row.get("recall") is None:
        return None, narrate.NO_GROUND_TRUTH
    # The inconclusive count shows only when a finding was inconclusive.
    unsure = narrate.explain_score(row, "the agent").get("inconclusive")
    extra = f" {unsure}" if unsure else ""
    if narrate.is_labeled(row["requirement"]):
        return narrate.percent(row["recall"]), (
            "Noncompliant packets the agent found, by the CSV's labels. "
            + narrate.labels_scope(run["requirement_id"])
            + extra
        )
    found = "Planted faults the agent found"
    return narrate.percent(row["recall"]), f"{found}.{extra}" if unsure else found


def _run_row(client: ApiClient, run: dict, titles: dict[str, str]) -> dcc.Link:
    status = run.get("status") or "unknown"
    recall, hint = _recall(client, run)
    return dcc.Link(
        [
            html.Span(className=f"size-2 shrink-0 rounded-full {_STATUS_DOT.get(status, 'bg-zinc-500')}"),
            html.Div(
                [
                    html.Div(
                        [
                            html.Span(f"Run {run['id']}", className="font-medium text-fg"),
                            html.Span(status.capitalize(), className="text-muted"),
                        ],
                        className="flex items-center gap-2 text-sm",
                    ),
                    html.Div(
                        [
                            html.Span(run["requirement_id"], className="font-mono"),
                            html.Span(titles.get(run["requirement_id"], ""), className="truncate"),
                            html.Span("·"),
                            html.Span(run.get("model") or "", className="truncate font-mono"),
                        ],
                        className="flex min-w-0 items-center gap-1.5 text-xs text-muted",
                    ),
                ],
                className="min-w-0 flex-1",
            ),
            html.Div(
                [
                    NumberTicker(
                        value=recall, suffix=" %" if recall is not None else "", className="text-lg font-semibold"
                    ),
                    html.Div("recall", className="text-[11px] text-muted"),
                ],
                title=hint,
                className="shrink-0 text-right leading-tight",
            ),
        ],
        href=f"/runs/{run['id']}",
        className=_ROW,
    )


def _runs_card(client: ApiClient, runs: list[dict], titles: dict[str, str]) -> BentoCard:
    return BentoCard(
        _list([_run_row(client, r, titles) for r in runs[:RECENT]], NO_RUNS),
        name="Latest agent runs",
        description="Recall is the share of planted faults that the agent found.",
        href="/ai",
        cta="Open AI Enabler",
        className="md:col-span-2",
    )


def _skills_card(skills: list[dict]) -> BentoCard:
    newest: dict[str, dict] = {}
    for skill in skills:
        if skill["name"] not in newest or skill["version"] > newest[skill["name"]]["version"]:
            newest[skill["name"]] = skill
    rows = [
        dcc.Link(
            [
                html.Div(s["name"], className="font-mono text-sm break-words text-fg"),
                html.Div(
                    [
                        html.Span(f"v{s['version']}", className="font-mono text-xs text-muted"),
                        html.Span(
                            s["status"].capitalize(),
                            className="rounded-full border px-2 py-0.5 text-xs font-medium "
                            + RULE_STATUS_CLASSES.get(s["status"], RULE_STATUS_CLASSES["draft"]),
                        ),
                    ],
                    className="mt-1 flex items-center gap-2",
                ),
            ],
            href="/policies?tab=skills",
            className=_SKILL_ROW,
        )
        for s in sorted(newest.values(), key=lambda s: s["name"])
    ]
    return BentoCard(
        _list(rows, NO_SKILLS),
        name="Skills",
        description="The reviewed instruction sheets that brief the agent.",
        href="/policies?tab=skills",
        cta="Open skills",
    )


def _how_card() -> BentoCard:
    return BentoCard(
        html.Div(
            [
                html.Div(
                    WorkflowCanvas(
                        id="home-canvas",
                        nodes=narrate.WORKFLOW_NODES,
                        edges=narrate.WORKFLOW_EDGES,
                        active=None,
                        done=[],
                        selected=None,
                        className="min-w-max border-0 bg-transparent p-0 py-2",
                    ),
                    className="overflow-x-auto",
                ),
                html.Div(
                    [actor_badge(label) for label in ("AI proposes", "Code decides", "You approve")],
                    className="mt-3 flex flex-wrap gap-1.5",
                ),
            ]
        ),
        name="How it works",
        description="The AI proposes rules, code decides the verdicts, and you approve every rule before it runs.",
        href="/ai",
        cta="See it on AI Enabler",
        className="md:col-span-2 xl:col-span-4",
    )


def _section_head(title: str, hint: str) -> html.Div:
    return html.Div(
        [
            html.H2(title, className="text-lg font-semibold tracking-tight text-fg"),
            html.P(hint, className="mt-0.5 text-sm text-muted"),
        ]
    )


def layout(client: ApiClient, protocol: str | None = None, **_query) -> html.Div:
    """Builds Home. `protocol` from the query string picks the hello-world cards, over the remembered choice."""
    alerts = []

    def load(fetch):
        result, alert = _guarded(fetch)
        if alert is not None:
            alerts.append(alert)
        return result or []

    requirements = load(client.requirements)
    captures = load(client.captures)
    runs = load(lambda: client.agent_runs(limit=RECENT))
    skills = load(client.skills)
    titles = {r["id"]: r["title"] for r in requirements}
    header = html.Div(
        [
            html.Div(
                [
                    html.H1("Welcome to Janett AI", className="text-2xl font-semibold tracking-tight text-fg"),
                    html.P(
                        "Check DIS or IPv6 traffic against each requirement, by hand or with the AI agent."
                        " Try a hello world to see a whole check, or start a new one.",
                        className="mt-1 max-w-2xl text-sm text-muted",
                    ),
                ]
            ),
            ShimmerButton(
                ["New check", icon("arrow", "size-4")],
                id="home-new",
                n_clicks=0,
                className="gap-2 px-6 py-3 text-base",
            ),
        ],
        className="flex flex-wrap items-end justify-between gap-4",
    )
    hello = html.Section(
        [
            _section_head(
                "Hello world",
                HELLO_HINT,
            ),
            _protocol_switch(chosen_protocol(protocol), protocol is not None),
            *_hello_grids(requirements, chosen_protocol(protocol)),
        ]
    )
    activity = BentoGrid(
        [_runs_card(client, runs, titles), _captures_card(captures), _skills_card(skills), _how_card()],
        className="mt-4 md:grid-cols-2 xl:grid-cols-4",
    )
    return html.Div(
        [
            dcc.Location(id="home-url", refresh="callback-nav"),
            *alerts,
            header,
            hello,
            html.Section([_section_head("Recent activity", "What happened lately, and how a check works."), activity]),
        ],
        className="flex flex-col gap-10",
    )


# Wiring


def register(app, client: ApiClient) -> None:
    @app.callback(
        Output("home-url", "href"),
        Output("alert", "children", allow_duplicate=True),
        Output("wizard", "data", allow_duplicate=True),
        Input({"type": "hello-try", "req": ALL}, "n_clicks"),
        Input("home-new", "n_clicks"),
        State("home-protocol", "value"),
        # Turns every Try it off until the hello world exists, so a double click can't create two captures.
        running=[(Output({"type": "hello-try", "req": ALL}, "disabled"), True, False)],
        prevent_initial_call=True,
    )
    def home_nav(_tries, _new, protocol):
        if not _clicked():
            return no_update, no_update, no_update
        return navigate(client, ctx.triggered_id, protocol)

    @app.callback(
        Output("home-hello-dis", "className"),
        Output("home-hello-ipv6", "className"),
        # Fires when the page mounts too, after the switch takes back the session's remembered choice.
        Input("home-protocol", "value"),
    )
    def show_protocol(protocol):
        return protocol_classes(protocol)
