"""The Rules page's views: pure functions from requirements and rules to Dash components.

Each rule reads as a sentence from `narrate.describe_rule`. Its JSON stays out of the page until you open
**Show JSON**. `janett_ai.ui.pages.rules` lays the views out and wires the callbacks.
"""

import json

from dash import html

from janett_ai.ui import narrate
from janett_ai.ui.citations import citation_chips
from janett_ai.ui.common import BUTTON, BUTTON_PRIMARY, CARD
from janett_ai.ui.pages.ai_views import RULE_STATUS_CLASSES, empty_note

ALL = "all"
CURRENT = "current"  # every status except retired: the default filter
STATUSES = ("draft", "reviewed", "approved", "retired")
NO_MATCH = "No rules match these filters."
NO_RULES = "No rules for this requirement yet."

_BADGE = "inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium"
_AUTHOR_CLASSES = {
    "AI": "border-violet-300 dark:border-violet-500/40 bg-violet-500/10 text-violet-700 dark:text-violet-300",
    "Seed": "border-line bg-raised text-muted",
}
_NEUTRAL = "border-line bg-raised text-fg"
# Each status offers only the step that the API allows next.
_NEXT_ACTION = {
    "draft": ("Mark reviewed", "review"),
    "reviewed": ("Approve", "approve"),
    "approved": ("Retire", "retire"),
}


def _badge(text: str, classes: str, title: str | None = None) -> html.Span:
    return html.Span(text, className=f"{_BADGE} {classes}", title=title)


def requirement_status(req: dict, rules: list[dict]) -> str:
    """Says how a requirement is covered: by JANETT, a seed rule, an approved rule, or no rule."""
    if req.get("covered_by_janett"):
        return "Covered by JANETT"
    approved = req.get("approved_rules") or []
    if any(r["author"] == "seed" and r["id"] in approved for r in rules):
        return "Seed rule"
    if approved:
        return "Approved rule"
    return "No rule"


def visible_rules(rules: list[dict]) -> list[dict]:
    """Drops each approved version that a newer approved version of the same rule replaces."""
    newest: dict[str, int] = {}
    for r in rules:
        if r["status"] == "approved":
            newest[r["id"]] = max(newest.get(r["id"], 0), r["version"])
    return [r for r in rules if r["status"] != "approved" or r["version"] == newest[r["id"]]]


def matches(rule: dict, status: str | None, search: str | None) -> bool:
    """True when `rule` passes the status filter and its ID, title, or sentence holds `search`.

    `status` is a rule status, `ALL`, or `CURRENT` (every status except retired). None means `CURRENT`.
    """
    status = status or CURRENT
    if status == CURRENT and rule["status"] == "retired":
        return False
    if status not in (ALL, CURRENT) and rule["status"] != status:
        return False
    needle = (search or "").strip().lower()
    if not needle:
        return True
    haystack = " ".join([rule["id"], rule.get("title") or "", narrate.describe_rule(rule)["sentence"]]).lower()
    return needle in haystack


def rule_json(rule: dict) -> html.Pre:
    """Shows the raw rule, as the API stores it."""
    body = {k: rule[k] for k in ("id", "version", "title", "cites", "applies_to", "kind", "params") if k in rule}
    return html.Pre(
        json.dumps(body, indent=2),
        className="mt-3 overflow-x-auto rounded-lg border border-line bg-raised/60 p-3 font-mono text-xs text-fg",
    )


def rule_card(rule: dict) -> html.Div:
    """Shows one rule as a sentence with its status, author, requirements, and the PDUs it applies to."""
    said = narrate.describe_rule(rule)
    ident = {"rule": rule["id"], "version": rule["version"]}
    status = rule["status"]
    label, action = _NEXT_ACTION.get(status, (None, None))
    buttons = []
    if action is not None:
        buttons.append(
            html.Button(
                label,
                id={"type": "rule-act", "action": action, **ident},
                n_clicks=0,
                className=BUTTON if action == "retire" else BUTTON_PRIMARY,
            )
        )
    buttons.append(html.Button("Show JSON", id={"type": "rule-json", **ident}, n_clicks=0, className=BUTTON))
    badges = [
        _badge(said["status"], RULE_STATUS_CLASSES.get(status, RULE_STATUS_CLASSES["draft"])),
        _badge(said["author"], _AUTHOR_CLASSES.get(said["author"], _NEUTRAL), title="Who wrote the rule"),
        *(_badge(c, f"{_NEUTRAL} font-mono", title="The requirement the rule checks") for c in said["cites"]),
        _badge(said["kind_label"], _NEUTRAL),
    ]
    critiques = [
        html.P(
            [html.Span(f"Critic ({c['verdict']}): ", className="font-medium text-fg"), c["remarks"]],
            className="text-xs text-muted",
        )
        for c in rule.get("critiques") or []
    ]
    return html.Div(
        [
            html.Div(
                [
                    html.Div(
                        [
                            html.P(said["sentence"], className="rule-sentence text-base font-medium text-fg"),
                            html.P(
                                [
                                    html.Span(f"{rule['id']} v{rule['version']}", className="font-mono"),
                                    html.Span(" · "),
                                    rule.get("title") or "Untitled rule",
                                ],
                                className="mt-0.5 text-xs text-muted",
                            ),
                        ],
                        className="min-w-0",
                    ),
                    html.Div(buttons, className="flex shrink-0 flex-wrap gap-2"),
                ],
                className="flex flex-wrap items-start justify-between gap-3",
            ),
            html.Div(
                [
                    *badges,
                    html.Span(
                        [
                            html.Span("Applies to ", className="text-muted"),
                            said["applies_to"][:1].lower() + said["applies_to"][1:]
                            if said["applies_to"].startswith("All ")
                            else said["applies_to"],
                        ],
                        className="ml-1 text-xs text-fg",
                    ),
                    *(
                        [html.Span("No longer runs", className="ml-1 text-xs font-medium text-muted")]
                        if status == "retired"
                        else []
                    ),
                ],
                className="mt-3 flex flex-wrap items-center gap-1.5",
            ),
            *(
                [
                    html.Div(
                        citation_chips("rules-cite", rule["resolved_citations"], f"{rule['id']}-{rule['version']}"),
                        className="mt-2",
                    )
                ]
                if rule.get("resolved_citations")
                else []
            ),
            *([html.Div(critiques, className="mt-2 flex flex-col gap-1")] if critiques else []),
            html.Div(id={"type": "rule-json-body", **ident}),
        ],
        className="rule-card rounded-lg border border-line bg-surface px-4 py-3.5"
        + (" opacity-60" if status == "retired" else ""),
    )


def _use_case_section(req: dict, status_text: str, cards: list) -> html.Section:
    head = [
        html.Span(req["id"], className="font-mono text-sm font-semibold text-violet-700 dark:text-violet-300"),
        html.H2(req["title"], className="text-sm font-semibold text-fg"),
        _badge(status_text, _NEUTRAL),
    ]
    extra = []
    if status_text == "No rule":
        if req.get("drafting") == "later":
            extra.append(html.Span("Drafting comes later for this requirement.", className="text-xs text-muted"))
        else:
            extra.append(
                html.Button("Draft with AI", id={"type": "draft", "req": req["id"]}, n_clicks=0, className=BUTTON)
            )
    return html.Section(
        [
            html.Div(
                [html.Div(head, className="flex flex-wrap items-center gap-2"), *extra],
                className="flex flex-wrap items-center justify-between gap-3",
            ),
            html.P(req.get("text") or "", className="mt-1 max-w-3xl text-sm text-muted"),
            html.Div(cards or [empty_note(NO_RULES)], className="mt-4 flex flex-col gap-3"),
        ],
        className=f"{CARD} p-5",
    )


def rules_view(
    requirements: list[dict],
    rules: list[dict],
    use_case: str | None = None,
    status: str | None = None,
    search: str | None = None,
    protocol: str | None = None,
) -> html.Div:
    """Groups the rules by requirement, filtered by protocol, requirement, status, and a search over ID, title, and sentence.

    `protocol` is "dis", "ipv6", or `ALL`; None means `ALL`. Retired rules show only when `status` is "retired" or
    `ALL`. Without a status or search filter, every chosen requirement shows, even one with no rules, so you can draft
    one.
    """
    shown = visible_rules(rules)
    filtering = bool((status and status not in (ALL, CURRENT)) or (search or "").strip())
    sections = []
    count = 0
    for req in requirements:
        if protocol and protocol != ALL and (req.get("protocol") or "dis") != protocol:
            continue
        if use_case and use_case != ALL and req["id"] != use_case:
            continue
        cards = [rule_card(r) for r in shown if req["id"] in r.get("cites", []) and matches(r, status, search)]
        if filtering and not cards:
            continue
        count += len(cards)
        sections.append(_use_case_section(req, requirement_status(req, rules), cards))
    summary = html.P(f"{count} {'rule' if count == 1 else 'rules'} shown", className="text-xs text-muted")
    return html.Div([summary, *(sections or [empty_note(NO_MATCH)])], className="flex flex-col gap-4")
