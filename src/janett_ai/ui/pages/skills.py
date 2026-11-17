"""The Skills page: edit skill text and move each version through review, approval, and retirement.

Skill versions list as cards. Select one to load its text into the editor.
"""

import re

from dash import ALL, Input, Output, State, ctx, dcc, html, no_update

from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import (
    BUTTON,
    BUTTON_PRIMARY,
    CARD,
    SECTION_HINT,
    SECTION_TITLE,
    _clicked,
    _guarded,
    error_alert,
)
from janett_ai.ui.pages.skills_views import (
    editor_head,
    parse_row_id,
    row_id,
    skills_view,
)

NO_NAME = "Add a frontmatter name to the skill text, or select a version first."
COVERAGE_NOTE = "The agent uses the newest approved version of the skill that covers the chosen requirement."
ACTIONS = {"skills-review": "review", "skills-approve": "approve", "skills-retire": "retire"}
_ENABLED_FOR = {"draft": "review", "reviewed": "approve", "approved": "retire"}

_TEXTAREA = (
    "block w-full rounded-lg border border-line bg-bg p-3 font-mono! text-xs! leading-relaxed! text-fg"
    " focus-visible:outline-2 focus-visible:outline-violet-500"
)


# Pure helpers


def action_buttons_disabled(status: str | None) -> dict[str, bool]:
    """Returns which lifecycle buttons are disabled for a version in `status`."""
    enabled = _ENABLED_FOR.get(status or "")
    return {action: action != enabled for action in ACTIONS.values()}


def frontmatter_name(text: str) -> str | None:
    """Returns the `name` from the text's frontmatter, if there is one."""
    match = re.match(r"\s*---\s*\n(.*?)\n---", text or "", re.DOTALL)
    if not match:
        return None
    found = re.search(r"^name:\s*(\S+)\s*$", match.group(1), re.MULTILINE)
    return found.group(1).strip("'\"") if found else None


def save(client: ApiClient, name: str, text: str) -> tuple[dict | None, html.Div | None]:
    """Saves `text` as a new draft version of skill `name`."""
    return _guarded(lambda: client.save_skill(name, text))


def run_action(client: ApiClient, action: str, name: str, version: int) -> tuple[dict | None, html.Div | None]:
    """Reviews, approves, or retires one skill version."""
    return _guarded(lambda: client.skill_action(action, name, version))


def render_list(client: ApiClient, selected: str | None):
    """Renders the skill cards into `(body, alert)`."""
    rows, alert = _guarded(client.skills)
    if alert:
        return no_update, alert
    requirements, alert = _guarded(client.requirements)
    return skills_view(rows, requirements or [], selected), alert or no_update


# Layout


def layout(client: ApiClient, **_query) -> html.Div:
    body, alert = render_list(client, None)
    return html.Div(
        [
            *([alert] if alert is not no_update else []),
            html.Div(
                [
                    html.H1("Skills", className="text-2xl font-semibold tracking-tight text-fg"),
                    html.P(
                        "The reviewed instruction sheets that brief the agent. " + COVERAGE_NOTE,
                        className="mt-1 max-w-2xl text-sm text-muted",
                    ),
                ]
            ),
            html.Div(
                [
                    html.Section(
                        [
                            html.H2("Versions", className=SECTION_TITLE),
                            html.P("Each version is a draft, reviewed, approved, or retired.", className=SECTION_HINT),
                            html.Div(body if body is not no_update else None, id="skills-list", className="mt-4"),
                        ],
                        className=f"{CARD} p-5",
                    ),
                    html.Section(
                        [
                            html.H2("Skill text", className=SECTION_TITLE),
                            html.Div(editor_head(None, None), id="skills-head", className="mt-1"),
                            dcc.Textarea(id="skills-text", value="", rows=28, className=_TEXTAREA + " mt-3"),
                            html.Div(
                                [
                                    html.Button(
                                        "Save as new version", id="skills-save", n_clicks=0, className=BUTTON_PRIMARY
                                    ),
                                    html.Button(
                                        "Review", id="skills-review", n_clicks=0, disabled=True, className=BUTTON
                                    ),
                                    html.Button(
                                        "Approve", id="skills-approve", n_clicks=0, disabled=True, className=BUTTON
                                    ),
                                    html.Button(
                                        "Retire", id="skills-retire", n_clicks=0, disabled=True, className=BUTTON
                                    ),
                                ],
                                className="mt-3 flex flex-wrap gap-2",
                            ),
                        ],
                        className=f"{CARD} p-5",
                    ),
                ],
                className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.5fr)]",
            ),
            dcc.Store(id="skills-selected", data=None),
            dcc.Store(id="skills-tick", data=0),
        ],
        className="flex flex-col gap-6",
    )


# Wiring


def register(app, client: ApiClient) -> None:
    @app.callback(
        Output("skills-selected", "data"),
        Input({"type": "skill-pick", "skill": ALL}, "n_clicks"),
        prevent_initial_call=True,
    )
    def pick(_clicks):
        trigger = ctx.triggered_id
        if not (isinstance(trigger, dict) and _clicked()):
            return no_update
        return trigger["skill"]

    @app.callback(
        Output("skills-list", "children"),
        Output("skills-text", "value"),
        Output("skills-head", "children"),
        Output("skills-review", "disabled"),
        Output("skills-approve", "disabled"),
        Output("skills-retire", "disabled"),
        Output("alert", "children", allow_duplicate=True),
        Input("skills-selected", "data"),
        Input("skills-tick", "data"),
        prevent_initial_call=True,
    )
    def refresh(selected, _tick):
        """Redraws the cards, and loads the selected version's text, header, and lifecycle buttons."""
        cards, alert = render_list(client, selected)
        if not selected:
            off = action_buttons_disabled(None)
            head = editor_head(None, None)
            return cards, no_update, head, off["review"], off["approve"], off["retire"], alert
        name, version = parse_row_id(selected)
        skill, skill_alert = _guarded(lambda: client.skill(name, version))
        if skill_alert:
            return (cards,) + (no_update,) * 5 + (skill_alert,)
        off = action_buttons_disabled(skill["status"])
        head = editor_head(selected, skill["status"])
        return cards, skill["text"], head, off["review"], off["approve"], off["retire"], alert

    @app.callback(
        Output("skills-selected", "data", allow_duplicate=True),
        Output("skills-tick", "data"),
        Output("alert", "children", allow_duplicate=True),
        Input("skills-save", "n_clicks"),
        Input("skills-review", "n_clicks"),
        Input("skills-approve", "n_clicks"),
        Input("skills-retire", "n_clicks"),
        State("skills-text", "value"),
        State("skills-selected", "data"),
        State("skills-tick", "data"),
        prevent_initial_call=True,
    )
    def change(_save, _review, _approve, _retire, text, selected, tick):
        nothing = (no_update,) * 3
        if not _clicked():
            return nothing
        if ctx.triggered_id == "skills-save":
            name = frontmatter_name(text or "") or (parse_row_id(selected)[0] if selected else None)
            if not name:
                return (no_update,) * 2 + (error_alert(NO_NAME),)
            result, alert = save(client, name, text or "")
            if alert:
                return (no_update,) * 2 + (alert,)
            selected = row_id(result["name"], result["version"])
        elif selected:
            _result, alert = run_action(client, ACTIONS[ctx.triggered_id], *parse_row_id(selected))
            if alert:
                return (no_update,) * 2 + (alert,)
        else:
            return nothing
        return selected, (tick or 0) + 1, None
