"""The Home page: the hello-world library, a way to start a new check, and what happened lately.

Each hello-world card generates a small capture with one planted fault for its use case, then opens the new-check
wizard on that capture, so a newcomer sees a check end to end in one click.
"""

import re
from urllib.parse import urlencode

from dash import ALL, Input, Output, ctx, dcc, html, no_update

from janett_ai.ui import narrate
from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import BUTTON_PRIMARY, _clicked, _guarded, actor_badge, icon
from janett_ai.ui.pages.ai_views import _STATUS_DOT, RULE_STATUS_CLASSES, empty_note
from janett_ui import BentoCard, BentoGrid, NumberTicker, ShimmerButton, WorkflowCanvas

RECENT = 5
COMING_LATER = "Coming later"
NO_CAPTURES = "No captures yet. Try a hello world, or start a new check."
NO_RUNS = "No agent runs yet. Run the agent from a new check or from AI analysis."
NO_SKILLS = "No skills yet."
SCORE_FAILED = "Couldn't load this run's score."

# Every use case shows these packet fields for context; a card lists only the fields that it checks.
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
    """Returns the URL that opens the new-check wizard at the mode step, on the use case's hello-world capture."""
    return "/new?" + urlencode({"capture": capture_id, "usecase": requirement_id, "step": "mode", "source": "hello"})


# Callback bodies


def try_hello_world(client: ApiClient, requirement_id: str):
    """Generates the use case's hello-world capture and returns `(wizard URL, None)`, or `(no_update, alert)`."""
    capture, alert = _guarded(lambda: client.hello_world(requirement_id))
    if alert is not None:
        return no_update, alert
    return wizard_url(capture["id"], requirement_id), None


def navigate(client: ApiClient, trigger):
    """Handles **New check** and **Try it**. Returns `(href, alert, wizard)`.

    Both start a new check, so they clear the wizard store: an abandoned guided check's banner doesn't come back.
    """
    if trigger == "home-new":
        return "/new", None, None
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
            title="This use case has no hello world yet.",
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
    row = next((s for s in full.get("score") or [] if s.get("requirement") == run["requirement_id"]), None)
    if row is None or row.get("recall") is None:
        return None, narrate.NO_GROUND_TRUTH
    return narrate.percent(row["recall"]), "Planted faults the agent found"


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
        cta="Open AI analysis",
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
            href="/skills",
            className=_SKILL_ROW,
        )
        for s in sorted(newest.values(), key=lambda s: s["name"])
    ]
    return BentoCard(
        _list(rows, NO_SKILLS),
        name="Skills",
        description="The reviewed instruction sheets that brief the agent.",
        href="/skills",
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
        cta="See it on AI analysis",
        className="md:col-span-2 xl:col-span-4",
    )


def _section_head(title: str, hint: str) -> html.Div:
    return html.Div(
        [
            html.H2(title, className="text-lg font-semibold tracking-tight text-fg"),
            html.P(hint, className="mt-0.5 text-sm text-muted"),
        ]
    )


def layout(client: ApiClient, **_query) -> html.Div:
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
                        "Check DIS traffic against each use case, by hand or with the AI agent."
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
                "Each one generates a small capture with one planted fault for its use case."
                " Try it to run a check on that capture.",
            ),
            BentoGrid([_hello_card(r) for r in requirements], className="mt-4 md:grid-cols-2 xl:grid-cols-4"),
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
        # Turns every Try it off until the hello world exists, so a double click can't create two captures.
        running=[(Output({"type": "hello-try", "req": ALL}, "disabled"), True, False)],
        prevent_initial_call=True,
    )
    def home_nav(_tries, _new):
        if not _clicked():
            return no_update, no_update, no_update
        return navigate(client, ctx.triggered_id)
