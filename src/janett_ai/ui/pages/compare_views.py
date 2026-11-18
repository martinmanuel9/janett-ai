"""The Compare page's views: pure functions from the API's comparison and rules runs to Dash components.

`janett_ai.ui.pages.compare` lays them out and wires the callbacks.
"""

import json

from dash import html

from janett_ai.ui import narrate
from janett_ai.ui.citations import citation_chips
from janett_ai.ui.common import CARD, SECTION_HINT, SECTION_TITLE
from janett_ai.ui.inspector import packet_chips
from janett_ai.ui.pages.ai_views import empty_note
from janett_ui import NumberTicker

HIDDEN = "hidden"
# How the results table names an outcome. "fail" and "error" stay as they are, since the row highlights match them.
OUTCOME_LABELS = {"not_evaluated": "not evaluated", "not_applicable": "not applicable"}
HIGHLIGHT = "compare-highlight"
NOT_RUN = "Not run"
NOTHING_TO_FIND = "Nothing to find"
PICK_CAPTURE = "Choose a capture to compare."
PICK_FAILING = "Select a row to see where its rule comes from. Select a failing row for its explanation too."
NO_SOURCE = "This rule cites no source."
NO_RUN_SELECTED = "Select Run approved rules, or pick an earlier run, to see each rule's verdict."
NOTHING_TO_SUMMARIZE = (
    "Nothing to compare yet. Review this capture by hand or run the agent, and a summary appears here."
)

# Each side of the comparison: its key in the API row, its column heading, a hint, and who `explain_score` names.
SIDES = (
    ("manual", "Manual review", "You flag packets by hand.", "you"),
    ("ai", "AI agent", "The agent investigates one requirement.", "the agent"),
    ("rules", "Approved rules", "Code runs the rules you approved.", "the approved rules"),
)
NOT_RUN_HINTS = {
    "manual": "Nobody has reviewed this capture by hand yet.",
    "ai": "The agent hasn't checked this requirement on this capture yet.",
    "rules": "The approved rules haven't run on this capture yet. Select Run approved rules below.",
}
LEGEND = (
    ("Recall", "the share of the planted faults that were found. Higher means fewer misses."),
    ("Precision", "the share of the flags that pointed at a planted fault. Higher means fewer false alarms."),
    ("Time", "how long the review by hand or the agent's run took. The approved rules aren't timed."),
)
# A labeled capture scores against its CSV's labels, so its legend counts noncompliant packets.
LABELED_LEGEND = (
    ("Recall", "the share of the packets labeled noncompliant that were found. Higher means fewer misses."),
    ("Precision", "the share of the flags that pointed at a noncompliant packet. Higher means fewer false alarms."),
    LEGEND[2],
)

_TH = "px-4 py-3 text-left align-bottom font-medium"
_TD = "px-4 py-3 align-top border-t border-line"
_ROW_ON = f"{HIGHLIGHT} bg-violet-500/[0.07] shadow-[inset_3px_0_0_var(--color-violet-500)]"


# The summary


def _is_this_check(requirement: str, usecase: str | None) -> bool:
    """True when a row is the guided check's: its requirement, or the labeled row for any IPv6 requirement."""
    if usecase is None:
        return False
    return requirement == usecase or (narrate.is_labeled(requirement) and usecase.startswith("IP6."))


def _checked(row: dict, usecase: str | None) -> bool:
    """True when someone checked this requirement: the agent ran it, or the review by hand had something to say."""
    if row["ai"] is not None:
        return True
    manual = row["manual"]
    if manual is None:
        return False
    if _is_this_check(row["requirement"], usecase):
        return True
    return bool(manual.get("planted") or manual.get("detected") or manual.get("false_alarms"))


def summary_sentences(data: dict, usecase: str | None = None) -> list[dict]:
    """Returns `{requirement, text}` for each checked requirement, with the wizard's requirement first."""
    rows = [r for r in data["rows"] if _checked(r, usecase)]
    rows.sort(key=lambda r: not _is_this_check(r["requirement"], usecase))
    return [{"requirement": r["requirement"], "text": narrate.compare_summary(r, usecase)} for r in rows]


def summary_view(data: dict, usecase: str | None = None) -> html.Section:
    """Builds the card at the top: one plain sentence per checked requirement."""
    sentences = summary_sentences(data, usecase)
    if sentences:
        items = [
            html.Li(
                s["text"],
                className="rounded-lg border border-violet-500/40 bg-violet-500/[0.07] px-4 py-3 text-base text-fg"
                if _is_this_check(s["requirement"], usecase)
                else "px-4 py-1.5 text-sm text-fg",
            )
            for s in sentences
        ]
        body = html.Ul(items, className="flex flex-col gap-1")
    else:
        body = html.P(NOTHING_TO_SUMMARIZE, className="text-sm text-muted")
    return html.Section(
        [
            html.H2("What the comparison says", className=SECTION_TITLE),
            html.P("One sentence for each requirement that you or the agent checked.", className=SECTION_HINT),
            html.Div(body, className="mt-4"),
        ],
        id="compare-summary",
        className=f"{CARD} p-5",
    )


# The comparison table


# The class of the expander under each scored cell, which spells out what its numbers mean.
WHY_CLASS = "jn-score-why"


def _metric(label: str, value, title: str) -> html.Div:
    """Shows one score: a label over a number, with a sentence that explains it on hover or keyboard focus.

    The same sentences are in the cell's **Why these scores** expander, for touch and screen-reader users.
    """
    shown = (
        html.Span(value, className="text-sm font-semibold text-fg")
        if isinstance(value, str)
        else NumberTicker(value=value, suffix=" %", className="text-lg font-semibold tracking-tight text-fg")
    )
    return html.Div(
        [html.Span(label, className="text-xs text-muted"), shown],
        title=title,
        tabIndex=0,
        className="flex min-w-0 cursor-help flex-col gap-0.5 rounded-md focus-visible:outline-2"
        " focus-visible:outline-violet-500",
    )


def _time_title(key: str, seconds) -> str:
    if key == "rules":
        return "Code runs the approved rules in moments, so they aren't timed."
    if seconds is None:
        return "The time wasn't recorded."
    took = narrate.format_seconds(seconds)
    if key == "manual":
        return f"Your review took {took}, from Start review to Submit review."
    return f"The agent's run took {took}."


def _quiet(text: str, title: str) -> html.Div:
    """Shows why a side has no scores: a short label, with the reason in plain view below it."""
    return html.Div(
        [
            html.Div(
                text,
                title=title,
                tabIndex=0,
                className="inline-flex cursor-help rounded-md border border-dashed border-line px-2.5 py-1 text-xs"
                " text-muted focus-visible:outline-2 focus-visible:outline-violet-500",
            ),
            html.P(title, className="mt-1.5 max-w-xs text-xs text-muted"),
        ]
    )


def _why(sentences: list[str]) -> html.Details:
    """Spells out a cell's scores in plain view, so they don't depend on hovering."""
    return html.Details(
        [
            html.Summary(
                "Why these scores",
                className="cursor-pointer text-xs font-medium text-muted hover:text-fg focus-visible:outline-2"
                " focus-visible:outline-violet-500",
            ),
            html.Ul([html.Li(s) for s in sentences], className="mt-1.5 flex flex-col gap-1 text-xs text-fg"),
        ],
        className=f"{WHY_CLASS} mt-2",
    )


def _your_reasons(reasons: dict[str, str] | None, agent: dict[str, str] | None = None) -> list:
    """Lists the reasons you gave for each packet you failed, in packet order.

    When the agent flagged the same packet, its reason shows beside yours.
    """
    if not reasons:
        return []
    agent = agent or {}
    return [
        html.Ul(
            [
                html.Li(
                    [
                        html.Span(f"Packet {packet}. ", className="font-mono"),
                        html.Span("Your reason:", className="font-medium"),
                        f" {reason}",
                        *(
                            [
                                html.Span(
                                    [html.Span("Agent's reason:", className="font-medium"), f" {agent[packet]}"],
                                    className="agent-reason block text-muted",
                                )
                            ]
                            if agent.get(packet)
                            else []
                        ),
                    ],
                    className="your-reason",
                )
                for packet, reason in sorted(reasons.items(), key=lambda item: int(item[0]))
            ],
            className="mt-2 flex flex-col gap-1 text-xs text-fg",
        )
    ]


def side_cell(row: dict, key: str, who: str) -> html.Td:
    """Shows one side of a row: recall, precision, and time, or why there's nothing to show."""
    side = row[key]
    labeled = narrate.is_labeled(row["requirement"])
    if side is None:
        return html.Td(_quiet(NOT_RUN, NOT_RUN_HINTS[key]), className=_TD)
    if side.get("planted") == 0 and not side.get("detected") and not side.get("false_alarms"):
        if labeled:
            title = "No labeled packet is noncompliant, and no flags were raised, so there's nothing to score."
        else:
            title = (
                f"No fault was planted for {row['requirement']}, and no flags were raised, so there's nothing to score."
            )
        return html.Td(_quiet(NOTHING_TO_FIND, title), className=_TD)
    said = narrate.explain_score(side, who, labeled)
    precision = said["precision"]
    if said["false_alarms"] != precision:
        precision += " " + said["false_alarms"]
    seconds = side.get("seconds")
    time = "Not timed" if key == "rules" else narrate.format_seconds(seconds)
    time_title = _time_title(key, seconds)
    # The inconclusive count shows only when a finding was inconclusive.
    unsure = said.get("inconclusive")
    passes = narrate.explain_passes(side, labeled) if key == "manual" else None
    metrics = [
        _metric("Recall", narrate.percent(side.get("recall")), said["recall"]),
        _metric("Precision", narrate.percent(side.get("precision")), precision),
        _metric("Time", time, time_title),
        *([_metric("Inconclusive", str(side["inconclusive"]), unsure)] if unsure else []),
    ]
    return html.Td(
        [
            html.Div(metrics, className="grid gap-3 " + ("grid-cols-4" if unsure else "grid-cols-3")),
            # Without ground truth, the note under the table already says why there are no scores.
            _why(
                ([said["recall"], precision] if side.get("planted") is not None else [])
                + ([unsure] if unsure else [])
                + ([passes] if passes else [])
                + [time_title]
            ),
            *(
                _your_reasons(side.get("manual_reason"), (row.get("ai") or {}).get("agent_reason"))
                if key == "manual"
                else []
            ),
        ],
        className=_TD,
    )


def _row(row: dict, usecase: str | None) -> html.Tr:
    on = _is_this_check(row["requirement"], usecase)
    labeled = narrate.is_labeled(row["requirement"])
    # A labeled capture's one row reads by its title alone, with how it's scored underneath.
    heading = (
        html.Span(narrate.LABELS_TITLE, className="text-sm font-semibold text-violet-700 dark:text-violet-300")
        if labeled
        else html.Span(
            row["requirement"], className="font-mono text-sm font-semibold text-violet-700 dark:text-violet-300"
        )
    )
    name = [
        html.Div(
            [
                heading,
                *(
                    [
                        html.Span(
                            "This check",
                            className="rounded-full bg-violet-500/15 px-2 py-0.5 text-xs font-medium"
                            " text-violet-700 dark:text-violet-300",
                        )
                    ]
                    if on
                    else []
                ),
            ],
            className="flex flex-wrap items-center gap-2",
        ),
        html.Div(
            "Scored against the CSV's labels" if labeled else row["title"],
            className="mt-0.5 text-sm " + ("text-muted" if labeled else "text-fg"),
        ),
    ]
    return html.Tr(
        [html.Td(name, className=_TD), *(side_cell(row, key, who) for key, _, _, who in SIDES)],
        className=_ROW_ON if on else "",
    )


def _colgroup() -> html.Colgroup:
    # Fixed widths, so the main table and the folded one line up.
    return html.Colgroup([html.Col(className="w-[22%]"), *(html.Col(className="w-[26%]") for _ in SIDES)])


def _table(rows: list[dict], usecase: str | None, ident: str | None = None) -> html.Table:
    head = html.Tr(
        [
            html.Th("Requirement (use case)", className=f"{_TH} text-xs text-muted"),
            *(
                html.Th(
                    [
                        html.Div(label, className="text-sm font-semibold text-fg"),
                        html.Div(hint, className="text-xs font-normal text-muted"),
                    ],
                    className=_TH,
                )
                for _, label, hint, _ in SIDES
            ),
        ],
        className="bg-raised/60",
    )
    table = html.Table(
        [_colgroup(), html.Thead(head), html.Tbody([_row(r, usecase) for r in rows])],
        className="w-full table-fixed border-collapse",
    )
    if ident:
        table.id = ident
    return table


def _planted(row: dict) -> bool:
    return any((row[key] or {}).get("planted") for key, *_ in SIDES)


def comparison_table(data: dict, usecase: str | None = None) -> html.Section:
    """Builds one row per requirement, with recall, precision, and time for manual review, the agent, and the rules.

    Each number explains itself on hover. Requirements with no planted fault and no run of the agent fold away
    under the table; the wizard's requirement is highlighted and never folds away. A short legend sits underneath.
    """
    rows = data["rows"]
    labeled = any(narrate.is_labeled(r["requirement"]) for r in rows)
    main = [r for r in rows if _is_this_check(r["requirement"], usecase) or r["ai"] is not None or _planted(r)]
    if not data["has_ground_truth"] or not main:
        main = rows
    rest = [r for r in rows if r not in main]
    parts = [] if data["has_ground_truth"] else [html.Div(empty_note(narrate.NO_GROUND_TRUTH), className="mb-3")]
    parts += [
        html.Div(_table(main, usecase, "compare-table"), className="overflow-hidden rounded-lg border border-line")
    ]
    if rest:
        parts.append(
            html.Details(
                [
                    html.Summary(
                        f"{len(rest)} more requirements, with no planted fault in this capture",
                        className="cursor-pointer py-2 text-sm text-muted hover:text-fg",
                    ),
                    html.Div(_table(rest, usecase), className="overflow-hidden rounded-lg border border-line"),
                ],
                className="mt-3",
            )
        )
    parts.append(
        html.Dl(
            [
                html.Div(
                    [html.Dt(term, className="font-medium text-fg"), html.Dd(text, className="text-muted")],
                    className="flex gap-1.5",
                )
                for term, text in (LABELED_LEGEND if labeled else LEGEND)
            ]
            + [
                html.Div(
                    "Hold the pointer over a number to read what it means for that requirement.", className="text-muted"
                )
            ],
            id="compare-legend",
            className="mt-4 flex flex-col gap-1 text-xs",
        )
    )
    return html.Section(
        [
            html.H2("Side by side", className=SECTION_TITLE),
            html.P("How each way of checking did on each requirement.", className=SECTION_HINT),
            html.Div(parts, className="mt-4"),
        ],
        className=f"{CARD} p-5",
    )


def compare_view(data: dict, usecase: str | None = None) -> html.Div:
    """Lays out the summary over the comparison table."""
    return html.Div([summary_view(data, usecase), comparison_table(data, usecase)], className="flex flex-col gap-6")


# The approved rules run


def results_rows(run: dict, rules: list[dict]) -> list[dict]:
    """Builds the results table's rows: one per verdict, with the requirements its rule cites.

    A row holds its failing packet numbers as text, such as "1, 4", because a table cell holds only plain values.
    """
    cites = {(r["id"], r["version"]): r["cites"] for r in rules}
    citations = {(r["id"], r["version"]): r.get("resolved_citations") or [] for r in rules}
    return [
        {
            "capture_id": run["capture_id"],
            "packets": ", ".join(map(str, v.get("packets") or [])),
            "rule_id": v["rule_id"],
            "cites": ", ".join(cites.get((v["rule_id"], v["rule_version"]), [])),
            "outcome": OUTCOME_LABELS.get(v["outcome"], v["outcome"]),
            "checked": v["checked"],
            "failed": v["failed"],
            "detail": v["detail"],
            "not_evaluated_text": narrate.not_evaluated(v.get("not_evaluated", 0), v["detail"]) or "",
            "explanation": v.get("explanation") or "",
            # A table cell holds only plain values, so the rule's citations travel as JSON text.
            "citations": json.dumps(citations.get((v["rule_id"], v["rule_version"]), [])),
        }
        for v in run["verdicts"]
    ]


def _score_table(score: list[dict]) -> html.Div:
    labeled = any(narrate.is_labeled(row["requirement"]) for row in score)
    heads = ("Requirement (use case)", "Noncompliant" if labeled else "Planted", "Detected", "False alarms")
    keys = ("requirement", "planted", "detected", "false_alarms")
    return html.Div(
        [
            html.H3(
                "Score against the CSV's labels" if labeled else "Score against planted faults",
                className="text-sm font-semibold text-fg",
            ),
            html.Div(
                html.Table(
                    [
                        html.Thead(
                            html.Tr(
                                [html.Th(h, className=f"{_TH} text-xs text-muted") for h in heads],
                                className="bg-raised/60",
                            )
                        ),
                        html.Tbody(
                            [
                                html.Tr(
                                    [
                                        html.Td(
                                            narrate.LABELS_TITLE
                                            if k == "requirement" and narrate.is_labeled(row[k])
                                            else row[k],
                                            className="border-t border-line px-4 py-2 text-sm text-fg",
                                        )
                                        for k in keys
                                    ]
                                )
                                for row in score
                            ]
                        ),
                    ],
                    id="score-table",
                    className="w-full border-collapse",
                ),
                className="mt-2 overflow-hidden rounded-lg border border-line",
            ),
        ],
        className="mt-6",
    )


def results_summary(run: dict) -> html.Div:
    """Names the run, and shows its score against the planted faults when the capture has some."""
    parts = [
        html.P(f"Run {run['id']} on capture {run['capture_id']}, {run['created']}", className="text-sm text-muted")
    ]
    if run.get("score") is not None:
        parts.append(_score_table(run["score"]))
    return html.Div(parts)


def row_packets(row: dict) -> list[int]:
    """Reads a results row's failing packet numbers."""
    return [int(p) for p in str(row.get("packets") or "").split(",") if p.strip().isdigit()]


def row_citations(row: dict) -> list[dict]:
    """Reads a results row's rule citations."""
    try:
        found = json.loads(row.get("citations") or "[]")
    except ValueError:
        return []
    return found if isinstance(found, list) else []


def _rule_citations(rule_id: str | None, citations: list[dict] | None) -> list:
    if not citations:
        return [html.P(NO_SOURCE, className="mt-2 text-xs text-muted")]
    return [
        html.Div(
            [
                html.Span(f"Where {rule_id} comes from", className="text-xs font-medium text-muted"),
                citation_chips("compare-cite", citations, rule_id or ""),
            ],
            className="mt-2 flex flex-wrap items-center gap-2",
        )
    ]


def _failing_packets(capture_id: int | None, packets: list[int] | None) -> list:
    if capture_id is None or not packets:
        return []
    return [
        html.Div(
            [
                html.Span("Failing packets", className="text-xs font-medium text-muted"),
                packet_chips("compare", capture_id, packets),
            ],
            className="mt-2 flex flex-wrap items-center gap-2",
        )
    ]


def explanation_view(
    rule_id: str | None,
    explanation: str | None,
    failing: bool,
    capture_id: int | None = None,
    packets: list[int] | None = None,
    citations: list[dict] | None = None,
) -> tuple[html.Div, bool]:
    """Shows a row's rule citations and, for a failing row, its explanation and failing packets.

    Returns `(panel, hide Explain)`. Without a `rule_id`, nothing is selected. **Explain** shows only for a failing
    row that has no explanation yet.
    """
    if rule_id is None:
        return html.P(PICK_FAILING, className="text-sm text-muted"), True
    if not failing:
        return html.Div(_rule_citations(rule_id, citations)), True
    chips = [*_failing_packets(capture_id, packets), *_rule_citations(rule_id, citations)]
    if explanation:
        return (
            html.Div(
                [
                    html.Div(f"Why {rule_id} failed", className="text-sm font-semibold text-fg"),
                    html.P(explanation, className="mt-1 text-sm text-fg"),
                    *chips,
                ]
            ),
            True,
        )
    note = html.P(f"No explanation yet for {rule_id}. Select Explain to ask for one.", className="text-sm text-muted")
    return html.Div([note, *chips]), False
