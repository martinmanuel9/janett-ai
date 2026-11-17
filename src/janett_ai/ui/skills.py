"""The Skills screen: edit skill text and move each version through review, approval, and retirement."""

import re

from dash import Input, Output, State, ctx, dash_table, dcc, html, no_update

from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import _CELL, _MUTED, _clicked, _guarded, error_alert

NO_NAME = "Add a frontmatter name to the skill text, or select a version first."
COVERAGE_NOTE = "The agent uses the newest approved version of the skill that covers the chosen requirement."
ACTIONS = {"skills-review": "review", "skills-approve": "approve", "skills-retire": "retire"}
_ENABLED_FOR = {"draft": "review", "reviewed": "approve", "approved": "retire"}


# Pure helpers


def row_id(name: str, version: int) -> str:
    return f"{name}:{version}"


def parse_row_id(value: str) -> tuple[str, int]:
    name, version = value.rsplit(":", 1)
    return name, int(version)


def table_rows(rows: list[dict]) -> list[dict]:
    """Flattens API skill versions into table rows; each row's `id` is `name:version`."""
    return [
        {
            "id": row_id(r["name"], r["version"]),
            "name": r["name"],
            "version": r["version"],
            "status": r["status"],
            "covers": ", ".join(r.get("covers") or r.get("skill", {}).get("covers", [])),
        }
        for r in rows
    ]


def skills_table(rows: list[dict]) -> dash_table.DataTable:
    """Lists skill versions with name, version, status, and the requirements each covers."""
    return dash_table.DataTable(
        id="skills-table",
        columns=[{"name": c.capitalize(), "id": c} for c in ("name", "version", "status", "covers")],
        data=table_rows(rows),
        row_selectable="single",
        selected_rows=[],
        style_cell=_CELL,
        page_size=15,
    )


def selected_id(data: list[dict] | None, selected_rows: list[int] | None) -> str | None:
    """Returns the `name:version` ID of the selected row, if any."""
    if data and selected_rows and selected_rows[0] < len(data):
        return data[selected_rows[0]]["id"]
    return None


def index_of(data: list[dict], wanted: str | None) -> list[int]:
    """Returns `selected_rows` that selects the row with ID `wanted`, or no rows."""
    return [i for i, d in enumerate(data) if d["id"] == wanted][:1]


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


# Layout and wiring


def layout() -> html.Div:
    return html.Div(
        [
            skills_table([]),
            html.P(COVERAGE_NOTE, style=_MUTED),
            dcc.Textarea(
                id="skills-text",
                value="",
                rows=30,
                style={"width": "100%", "fontFamily": "monospace", "margin": "8px 0"},
            ),
            html.Div(
                [
                    html.Button("Save as new version", id="skills-save", n_clicks=0),
                    html.Button("Review", id="skills-review", n_clicks=0, disabled=True, style={"marginLeft": "8px"}),
                    html.Button("Approve", id="skills-approve", n_clicks=0, disabled=True, style={"marginLeft": "8px"}),
                    html.Button("Retire", id="skills-retire", n_clicks=0, disabled=True, style={"marginLeft": "8px"}),
                ]
            ),
            dcc.Store(id="skills-tick", data=0),
        ]
    )


def register(app, client: ApiClient) -> None:
    @app.callback(
        Output("skills-table", "data"),
        Output("skills-table", "selected_rows"),
        Output("alert", "children", allow_duplicate=True),
        # Fires when the page mounts, so the table loads every time the page opens.
        Input("skills-table", "id"),
        State("skills-table", "data"),
        State("skills-table", "selected_rows"),
        prevent_initial_call="initial_duplicate",
    )
    def load_table(_id, data, selected_rows):
        rows, alert = _guarded(client.skills)
        if alert:
            return no_update, no_update, alert
        fresh = table_rows(rows)
        return fresh, index_of(fresh, selected_id(data, selected_rows)), no_update

    @app.callback(
        Output("skills-text", "value"),
        Output("skills-review", "disabled"),
        Output("skills-approve", "disabled"),
        Output("skills-retire", "disabled"),
        Output("alert", "children", allow_duplicate=True),
        Input("skills-table", "selected_rows"),
        Input("skills-tick", "data"),
        State("skills-table", "data"),
        prevent_initial_call=True,
    )
    def load_text(selected_rows, _tick, data):
        selected = selected_id(data, selected_rows)
        if not selected:
            off = action_buttons_disabled(None)
            return no_update, off["review"], off["approve"], off["retire"], no_update
        name, version = parse_row_id(selected)
        skill, alert = _guarded(lambda: client.skill(name, version))
        if alert:
            return no_update, no_update, no_update, no_update, alert
        off = action_buttons_disabled(skill["status"])
        return skill["text"], off["review"], off["approve"], off["retire"], no_update

    @app.callback(
        Output("skills-table", "data", allow_duplicate=True),
        Output("skills-table", "selected_rows", allow_duplicate=True),
        Output("skills-tick", "data"),
        Output("alert", "children", allow_duplicate=True),
        Input("skills-save", "n_clicks"),
        Input("skills-review", "n_clicks"),
        Input("skills-approve", "n_clicks"),
        Input("skills-retire", "n_clicks"),
        State("skills-text", "value"),
        State("skills-table", "data"),
        State("skills-table", "selected_rows"),
        State("skills-tick", "data"),
        prevent_initial_call=True,
    )
    def change(_save, _review, _approve, _retire, text, data, selected_rows, tick):
        nothing = (no_update,) * 4
        if not _clicked():
            return nothing
        selected = selected_id(data, selected_rows)
        if ctx.triggered_id == "skills-save":
            name = frontmatter_name(text or "") or (parse_row_id(selected)[0] if selected else None)
            if not name:
                return (no_update,) * 3 + (error_alert(NO_NAME),)
            result, alert = save(client, name, text or "")
            if alert:
                return (no_update,) * 3 + (alert,)
            selected = row_id(result["name"], result["version"])
        elif selected:
            _result, alert = run_action(client, ACTIONS[ctx.triggered_id], *parse_row_id(selected))
            if alert:
                return (no_update,) * 3 + (alert,)
        else:
            return nothing
        rows, alert = _guarded(client.skills)
        if alert:
            return (no_update,) * 3 + (alert,)
        fresh = table_rows(rows)
        return fresh, index_of(fresh, selected), (tick or 0) + 1, None
