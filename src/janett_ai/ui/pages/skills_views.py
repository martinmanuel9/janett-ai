"""The Skills page's views: pure functions from skill versions to Dash components.

`janett_ai.ui.pages.skills` lays the page out and wires the callbacks.
"""

from dash import html

from janett_ai.ui.common import SECTION_HINT
from janett_ai.ui.pages.ai_views import RULE_STATUS_CLASSES, empty_note

NO_SKILLS = "No skills yet."
EMPTY_EDITOR = "Select a skill version to edit its text, or write a new skill and save it."

_BADGE = "inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium"
_CHIP = "inline-flex items-center gap-1.5 rounded-md border border-line bg-raised/60 px-1.5 py-0.5 text-xs text-fg"
_ROW = (
    "skill-card block w-full rounded-lg border bg-surface px-4 py-3 text-left transition-colors hover:bg-raised"
    " focus-visible:outline-2 focus-visible:outline-violet-500"
)


def row_id(name: str, version: int) -> str:
    return f"{name}:{version}"


def parse_row_id(value: str) -> tuple[str, int]:
    name, version = value.rsplit(":", 1)
    return name, int(version)


def covers_of(row: dict) -> list[str]:
    """Returns the requirement IDs that a skill version covers."""
    return list(row.get("covers") or row.get("skill", {}).get("covers", []))


def status_badge(status: str) -> html.Span:
    return html.Span(
        status.capitalize(), className=f"{_BADGE} {RULE_STATUS_CLASSES.get(status, RULE_STATUS_CLASSES['draft'])}"
    )


def cover_chips(covers: list[str], requirements: list[dict]) -> list[html.Span]:
    """Shows each covered requirement as a chip with its ID and title."""
    titles = {r["id"]: r["title"] for r in requirements}
    return [
        html.Span(
            [html.Span(c, className="font-mono font-semibold text-violet-700 dark:text-violet-300"), titles.get(c, "")],
            className=_CHIP,
            title="A requirement this skill covers",
        )
        for c in covers
    ]


STYLE_NOTE = "Writing style that every role reads"


def skill_card(row: dict, requirements: list[dict], selected: bool) -> html.Button:
    covers = covers_of(row)
    return html.Button(
        [
            html.Div(
                [
                    html.Span(row["name"], className="font-mono text-sm font-medium break-all text-fg"),
                    html.Span(f"v{row['version']}", className="font-mono text-xs text-muted"),
                    status_badge(row["status"]),
                ],
                className="flex flex-wrap items-center gap-2",
            ),
            html.Div(
                [html.Span(STYLE_NOTE, className="text-xs text-muted")]
                if (row.get("skill") or {}).get("kind") == "style"
                else cover_chips(covers, requirements)
                or [html.Span("Covers no requirements", className="text-xs text-muted")],
                className="mt-2 flex flex-wrap gap-1.5",
            ),
        ],
        id={"type": "skill-pick", "skill": row_id(row["name"], row["version"])},
        n_clicks=0,
        className=f"{_ROW} " + ("border-violet-500 ring-1 ring-violet-500" if selected else "border-line"),
        **{"aria-pressed": "true" if selected else "false"},
    )


def skills_view(rows: list[dict], requirements: list[dict], selected: str | None) -> html.Div:
    """Lists every skill version as a card, grouped by name with the newest version first."""
    if not rows:
        return html.Div(empty_note(NO_SKILLS))
    ordered = sorted(rows, key=lambda r: (r["name"], -r["version"]))
    cards = [skill_card(r, requirements, row_id(r["name"], r["version"]) == selected) for r in ordered]
    return html.Div(cards, className="flex flex-col gap-2")


def editor_head(selected: str | None, status: str | None) -> html.Div:
    """Names the version in the editor, with its status."""
    if not selected:
        return html.Div(html.P(EMPTY_EDITOR, className=SECTION_HINT))
    name, version = parse_row_id(selected)
    return html.Div(
        [
            html.Span(name, className="font-mono text-sm font-medium text-fg"),
            html.Span(f"v{version}", className="font-mono text-xs text-muted"),
            *([status_badge(status)] if status else []),
        ],
        className="flex flex-wrap items-center gap-2",
    )
