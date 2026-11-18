"""The Compare page: the summary, the comparison table, and the approved rules run."""

from dash import no_update

from janett_ai.ui import narrate
from janett_ai.ui.client import ApiError
from janett_ai.ui.pages import compare, compare_views
from tests.ui.test_callbacks import FakeClient, text_of

SIDE = {"planted": 2, "detected": 2, "false_alarms": 0, "precision": 1.0, "recall": 1.0}
NOTHING = {"planted": 0, "detected": 0, "false_alarms": 0, "precision": None, "recall": None}
UNKNOWN = dict.fromkeys(SIDE)


def _row(requirement="UC1.4", **over):
    row = {
        "requirement": requirement,
        "title": "Length",
        "manual": {**SIDE, "seconds": 140, "review_id": 3},
        "ai": None,
        "rules": {**SIDE, "run_id": 4},
    }
    return {**row, **over}


def _data(*rows, ground_truth=True):
    return {"capture_id": 1, "has_ground_truth": ground_truth, "rows": list(rows) or [_row()]}


def _walk(node):
    yield node
    children = getattr(node, "children", None)
    for child in children if isinstance(children, list | tuple) else [children]:
        if hasattr(child, "to_plotly_json"):
            yield from _walk(child)


def _of_type(node, name: str) -> list:
    return [c for c in _walk(node) if type(c).__name__ == name]


def _titles(node) -> list[str]:
    return [c.title for c in _walk(node) if getattr(c, "title", None)]


def _folds(node) -> list:
    """The folded group of quiet use cases, not the per-cell score explanations."""
    return [d for d in _of_type(node, "Details") if compare_views.WHY_CLASS not in (d.className or "")]


def _by_id(node, ident):
    (found,) = [c for c in _walk(node) if getattr(c, "id", None) == ident]
    return found


# The comparison table


def test_table_scores_are_tickers_with_explanations():
    table = compare_views.comparison_table(_data())
    tickers = _of_type(table, "NumberTicker")
    # Manual and rules each show recall and precision.
    assert [t.value for t in tickers] == [100, 100, 100, 100]
    titles = _titles(table)
    assert "You found 2 of the 2 planted faults." in titles
    assert "The approved rules found 2 of the 2 planted faults." in titles
    assert any(t.startswith("2 of 2 flags you raised pointed at a planted fault.") for t in titles)
    text = text_of(table)
    assert "2 min 20 s" in text
    for heading in (
        "Requirement (use case)",
        "Manual review",
        "AI agent",
        "Approved rules",
        "Recall",
        "Precision",
        "Time",
    ):
        assert heading in text


def test_score_explanations_work_without_a_mouse():
    """The sentences were only in `title=`, which keyboard and touch users can't read."""
    table = compare_views.comparison_table(_data())
    whys = [d for d in _of_type(table, "Details") if compare_views.WHY_CLASS in (d.className or "")]
    # Manual review and the approved rules have scores; the agent hasn't run.
    assert len(whys) == 2
    manual = text_of(whys[0])
    assert "You found 2 of the 2 planted faults." in manual and "2 of 2 flags you raised" in manual
    assert "Your review took 2 min 20 s" in manual
    # Every element with a tooltip can take the keyboard focus.
    titled = [c for c in _walk(table) if getattr(c, "title", None)]
    assert titled and all(getattr(c, "tabIndex", None) == 0 for c in titled)
    # A side that hasn't run says why in plain view.
    assert compare_views.NOT_RUN_HINTS["ai"] in [getattr(c, "children", None) for c in _walk(table)]


def test_a_side_that_has_not_run_says_so_clearly():
    table = compare_views.comparison_table(_data())
    assert text_of(table).count(compare_views.NOT_RUN) == 1
    assert compare_views.NOT_RUN_HINTS["ai"] in _titles(table)


def test_legend_sits_under_the_table():
    table = compare_views.comparison_table(_data())
    text = text_of(table)
    assert "Recall" in text and "share of the planted faults" in text
    assert text.index("compare-legend") > text.index("compare-table")


def test_without_ground_truth_the_note_shows_once_and_tooltips_say_why():
    manual = {**UNKNOWN, "seconds": 140, "review_id": 3}
    data = _data(_row(manual=manual, rules=None), _row("UC1.5", manual=manual, rules=None), ground_truth=False)
    table = compare_views.comparison_table(data)
    notes = [c for c in _walk(table) if getattr(c, "children", None) == narrate.NO_GROUND_TRUTH]
    assert len(notes) == 1
    assert narrate.NO_GROUND_TRUTH in _titles(table)
    assert "2 min 20 s" in text_of(table)
    assert [t.value for t in _of_type(table, "NumberTicker")] == [None] * 4


def test_use_cases_with_nothing_planted_fold_away():
    quiet = _row("UC1.5", title="LVC", manual={**NOTHING, "seconds": 140}, rules={**NOTHING, "run_id": 4})
    table = compare_views.comparison_table(_data(_row(), quiet))
    (folded,) = _folds(table)
    assert "UC1.5" in text_of(folded) and "UC1.4" not in text_of(folded)
    assert compare_views.NOTHING_TO_FIND in text_of(folded)


def test_the_wizards_use_case_is_highlighted():
    quiet = _row("UC1.5", title="LVC", manual={**NOTHING, "seconds": 140})
    table = compare_views.comparison_table(_data(_row(), quiet), usecase="UC1.5")
    highlighted = [c for c in _walk(table) if compare_views.HIGHLIGHT in (getattr(c, "className", "") or "")]
    assert len(highlighted) == 1 and "UC1.5" in text_of(highlighted[0])
    # The highlighted use case never folds away.
    assert not _folds(table)


# The summary


def test_summary_has_one_sentence_per_checked_use_case():
    ai = {**SIDE, "seconds": 21, "run_id": 9}
    quiet = _row("UC1.5", title="LVC", manual={**NOTHING, "seconds": 140})
    data = _data(_row(ai=ai), quiet)
    text = text_of(compare_views.summary_view(data))
    assert narrate.compare_summary(data["rows"][0]) in text
    assert "UC1.5" not in text


def test_summary_puts_the_wizards_use_case_first():
    ai = {**SIDE, "seconds": 21, "run_id": 9}
    data = _data(_row(ai=ai), _row("UC1.5", title="LVC", ai=ai))
    sentences = compare_views.summary_sentences(data, "UC1.5")
    assert [s["requirement"] for s in sentences] == ["UC1.5", "UC1.4"]
    assert sentences[0]["text"] == narrate.compare_summary(data["rows"][1])


def test_summary_without_any_check():
    data = _data(_row(manual=None, rules=None))
    assert compare_views.NOTHING_TO_SUMMARIZE in text_of(compare_views.summary_view(data))


# Rendering and the page


def test_render_compare_without_capture_and_on_error():
    body, alert = compare.render_compare(FakeClient(), None)
    assert compare_views.PICK_CAPTURE in text_of(body) and alert is no_update
    body, alert = compare.render_compare(FakeClient(compare=ApiError(404, "no capture 9")), 9)
    assert body is no_update and "no capture 9" in text_of(alert)


def test_render_compare_ok_and_highlights_the_use_case():
    client = FakeClient(compare=_data())
    body, alert = compare.render_compare(client, 1, "UC1.4")
    assert client.calls == [("compare", (1,))] and alert is no_update
    assert "UC1.4" in text_of(body) and compare_views.HIGHLIGHT in text_of(body)


def test_page_preselects_the_capture_and_keeps_the_use_case():
    client = FakeClient(captures=[{"id": 9, "name": "hello"}])
    page = compare.page_layout(client, capture="9", usecase="UC1.4")
    (picker,) = [d for d in _of_type(page, "Dropdown") if d.id == "compare-capture"]
    assert picker.value == 9 and picker.persistence is True
    assert _by_id(page, "compare-usecase").data == "UC1.4"
    # An unknown capture is ignored rather than shown as a bad value.
    page = compare.page_layout(client, capture="77")
    (picker,) = [d for d in _of_type(page, "Dropdown") if d.id == "compare-capture"]
    assert picker.value is None


def test_compare_body_callback_reads_only_the_compare_page():
    from janett_ai.ui import app as ui

    app = ui.create_dash(FakeClient())
    keys = [k for k in app.callback_map if "compare-body.children" in k]
    assert keys
    spec = app.callback_map[keys[0]]
    assert [i["id"] for i in spec["inputs"]] == ["compare-capture", "compare-refresh"]
    assert [s["id"] for s in spec["state"]] == ["compare-usecase"]


# The approved rules run

RUN = {
    "id": 1,
    "capture_id": 3,
    "created": "2026-11-16",
    "verdicts": [
        {
            "rule_id": "r1",
            "rule_version": 1,
            "outcome": "fail",
            "checked": 5,
            "failed": 2,
            "packets": [1],
            "detail": "bad",
            "explanation": None,
        }
    ],
    "score": [{"requirement": "UC1.1", "planted": 1, "detected": 1, "false_alarms": 0}],
}


def test_results_rows_and_score():
    rules = [{"id": "r1", "version": 1, "cites": ["UC1.1"]}]
    body, rows, wrap, alert = compare.render_results(FakeClient(get_run=RUN, rules=rules), 1)
    assert alert is no_update and wrap != compare_views.HIDDEN
    assert rows == [
        {
            "capture_id": 3,
            "packets": "1",
            "rule_id": "r1",
            "cites": "UC1.1",
            "outcome": "fail",
            "checked": 5,
            "failed": 2,
            "detail": "bad",
            "not_evaluated_text": "",
            "explanation": "",
            "citations": "[]",
        }
    ]
    text = text_of(body)
    assert "score-table" in text and "False alarms" in text and "UC1.1" in text


def test_results_without_score_or_run():
    body, rows, wrap, _ = compare.render_results(FakeClient(get_run={**RUN, "score": None}, rules=[]), 1)
    assert "score-table" not in text_of(body)
    body, rows, wrap, alert = compare.render_results(FakeClient(), None)
    assert rows == [] and wrap == compare_views.HIDDEN and alert is no_update
    assert compare_views.NO_RUN_SELECTED in text_of(body)


def test_results_error_goes_to_the_alert():
    boom = ApiError(0, "could not reach the API")
    body, rows, wrap, alert = compare.render_results(FakeClient(get_run=boom, rules=boom), 1)
    assert body is no_update and rows is no_update and wrap is no_update
    assert "could not reach the API" in text_of(alert)


def test_results_table_highlights_failures_and_errors():
    s = text_of(compare.layout())
    assert "{outcome} = fail" in s and "{outcome} = error" in s


def test_run_and_select_returns_options_holding_the_value():
    """Dash 4.5's Dropdown clears a value that isn't in its options, so both come back together."""
    client = FakeClient(
        run={"id": 7, "capture_id": 3, "verdicts": []},
        runs=[{"id": 7, "capture_id": 3, "created": "t"}, {"id": 6, "capture_id": 3, "created": "t"}],
    )
    options, value, alert = compare.run_and_select(client, 3)
    assert value == 7 and value in [o["value"] for o in options] and alert is None
    assert client.calls[0] == ("run", (3,))


def test_run_and_select_error_leaves_picker_alone():
    options, value, alert = compare.run_and_select(FakeClient(run=ApiError(409, "no manifest loaded")), 3)
    assert options is no_update and value is no_update
    assert "no manifest loaded" in text_of(alert)


def test_run_picker_lists_runs():
    client = FakeClient(runs=[{"id": 2, "capture_id": 1, "created": "t"}, {"id": 1, "capture_id": 1, "created": "t"}])
    options, alert = compare.run_options(client)
    assert [o["value"] for o in options] == [2, 1] and alert is no_update


# The explanation


ROWS = [
    {"rule_id": "r1", "outcome": "fail", "explanation": ""},
    {"rule_id": "r2", "outcome": "pass", "explanation": ""},
    {"rule_id": "r3", "outcome": "fail", "explanation": "The length is off."},
]


def test_explain_button_and_panel_are_always_in_the_layout():
    page = compare.layout()
    for ident in ("explain-btn", "explain-panel", "results-table"):
        _by_id(page, ident)
    assert _by_id(page, "explain-btn").hidden is True


def test_explain_selected_shows_the_button_only_when_it_can_help():
    client = FakeClient(explain="Because the length is off.")
    panel, hidden, alert = compare.explain_selected(client, 1, ROWS, [], False)
    assert compare_views.PICK_FAILING in text_of(panel) and hidden is True and alert is None
    panel, hidden, _ = compare.explain_selected(client, 1, ROWS, [1], False)
    assert "Select Explain" not in text_of(panel) and hidden is True
    panel, hidden, _ = compare.explain_selected(client, 1, ROWS, [0], False)
    assert "No explanation yet for r1" in text_of(panel) and hidden is False
    panel, hidden, _ = compare.explain_selected(client, 1, ROWS, [2], False)
    assert "The length is off." in text_of(panel) and hidden is True
    assert client.calls == []
    panel, hidden, alert = compare.explain_selected(client, 1, ROWS, [0], True)
    assert "Because the length is off." in text_of(panel) and hidden is True and alert is None
    assert client.calls == [("explain", (1, "r1"))]


def test_explain_error_keeps_the_button():
    client = FakeClient(explain=ApiError(503, "model offline"))
    panel, hidden, alert = compare.explain_selected(client, 1, ROWS, [0], True)
    assert hidden is False and "model offline" in text_of(alert)
    assert "No explanation yet for r1" in text_of(panel)


def test_run_controls_live_on_the_compare_page():
    page = compare.layout()
    for ident in ("compare-run", "run-select", "results-body", "export-json", "export-csv", "download"):
        _by_id(page, ident)
    assert "Approved rules run" in text_of(page)


# A labeled IPv6 capture


def _labeled_data():
    side = {"planted": 4, "detected": 3, "false_alarms": 1, "precision": 0.75, "recall": 0.75}
    row = {
        "requirement": "IP6.*",
        "title": "All IPv6 checks",
        "manual": {**side, "seconds": 90, "review_id": 2},
        "ai": None,
        "rules": None,
    }
    return {"capture_id": 5, "has_ground_truth": True, "rows": [row]}


def test_a_labeled_capture_has_one_row_scored_from_its_labels():
    view = compare_views.compare_view(_labeled_data(), "IP6.3")
    text = text_of(view)
    assert "All IPv6 checks" in text and "IP6.*" not in text
    assert "The score comes from the CSV's labels, with unlabeled packets left out." in text
    assert "manual review found 3 of the 4 noncompliant packets" in text
    assert "planted" not in text.lower()
    (table,) = [c for c in _walk(view) if getattr(c, "id", None) == "compare-table"]
    assert len(_of_type(table, "Tr")) == 2  # the head and the one row
    assert compare_views.HIGHLIGHT in text  # the guided check's IPv6 use case lands on the one row


def test_a_verdict_that_evaluated_nothing_says_why_and_never_looks_passed():
    run = {
        **RUN,
        "verdicts": [
            {
                "rule_id": "SEED6-PAYLOAD-LENGTH",
                "rule_version": 1,
                "outcome": "not_evaluated",
                "checked": 0,
                "failed": 0,
                "not_evaluated": 3,
                "packets": [],
                "detail": "3 not evaluated: captured_payload_length is missing",
                "explanation": None,
            }
        ],
        "score": None,
    }
    _, rows, _, _ = compare.render_results(FakeClient(get_run=run, rules=[]), 1)
    assert rows[0]["not_evaluated_text"] == "3 not evaluated (missing captured payload length)"
    assert rows[0]["outcome"] == "not evaluated"
    styles = text_of(compare.layout())
    assert "{outcome} = pass" not in styles


def test_compare_cells_mention_inconclusive_only_above_zero():
    quiet = compare_views.comparison_table(_data(_row(ai={**SIDE, "seconds": 30, "inconclusive": 0})))
    assert "nconclusive" not in text_of(quiet)
    table = compare_views.comparison_table(_data(_row(ai={**SIDE, "seconds": 30, "inconclusive": 2})))
    text = text_of(table)
    assert text.count("Inconclusive") == 1
    assert any("2 packets" in t and "inconclusive" in t for t in _titles(table))
    titled = [c for c in _walk(table) if getattr(c, "title", None)]
    assert all(getattr(c, "tabIndex", None) == 0 for c in titled)


def test_manual_cell_shows_your_reason_for_each_failed_packet():
    manual = {**SIDE, "seconds": 140, "review_id": 3, "manual_reason": {"12": "wrong length", "3": "bad PDU"}}
    table = compare_views.comparison_table(_data(_row(manual=manual)))
    text = text_of(table)
    assert text.count("Your reason:") == 2
    assert text.index("bad PDU") < text.index("wrong length")
    assert "Your reason:" not in text_of(compare_views.comparison_table(_data()))


def test_manual_cell_shows_the_agents_reason_beside_yours():
    manual = {**SIDE, "seconds": 140, "review_id": 3, "manual_reason": {"12": "wrong length", "3": "bad PDU"}}
    ai = {**SIDE, "seconds": 9, "run_id": 5, "model": "fake:m", "agent_reason": {"12": "invented agent text"}}
    text = text_of(compare_views.comparison_table(_data(_row(manual=manual, ai=ai))))
    assert text.count("Agent's reason:") == 1
    assert text.index("wrong length") < text.index("invented agent text")


def test_manual_cell_explains_its_pass_counts():
    manual = {**SIDE, "seconds": 140, "review_id": 3, "passed_clean": 4, "passed_faulty": 1}
    text = text_of(compare_views.comparison_table(_data(_row(manual=manual))))
    assert "You passed 4 clean packets and 1 faulty packet." in text
    assert "You passed" not in text_of(compare_views.comparison_table(_data()))
