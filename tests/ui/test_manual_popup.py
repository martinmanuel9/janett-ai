"""Tests for the Manual review popup's verdicts (D81)."""

from janett_ai.ui.pages import manual
from janett_ai.ui.wizard import HIDDEN
from tests.ui.test_callbacks import text_of

BULK = {"requirement": "UC1.1", "packets": [2, 5, 8], "verdict": "pass", "reason": "", "field": None}


def test_set_verdict_replaces_the_packets_verdict_for_the_requirement():
    other = {**BULK, "requirement": "UC1.4"}
    new, message = manual.set_verdict([BULK, other], "UC1.1", 5, "fail", " Version 6 ", "protocol_version")
    assert message is None
    assert new == [
        {**BULK, "packets": [2, 8]},
        other,
        {"requirement": "UC1.1", "packets": [5], "verdict": "fail", "reason": "Version 6", "field": "protocol_version"},
    ]


def test_set_verdict_drops_a_verdict_left_with_no_packets():
    single = {**BULK, "packets": [5]}
    new, _ = manual.set_verdict([single], "UC1.1", 5, "pass", "", None)
    assert new == [{"requirement": "UC1.1", "packets": [5], "verdict": "pass", "reason": "", "field": None}]


def test_set_verdict_refuses_a_fail_without_a_reason_or_requirement():
    assert manual.set_verdict([BULK], "UC1.1", 5, "fail", "  ", None) == ([BULK], manual.NO_FAIL_REASON)
    assert manual.set_verdict([BULK], None, 5, "pass", "", None) == ([BULK], manual.NO_REQUIREMENT)
    assert manual.set_verdict([BULK], "UC1.1", None, "pass", "", None) == ([BULK], manual.NO_SELECTION)


def test_clear_verdict_removes_only_that_packet():
    assert manual.clear_verdict([BULK], "UC1.1", 5) == [{**BULK, "packets": [2, 8]}]
    assert manual.clear_verdict([BULK], "UC1.4", 5) == [BULK]


def test_the_popup_shows_the_packets_verdict_and_remove_only_when_it_has_one():
    verdict = manual.packet_verdict([{**BULK, "verdict": "fail", "reason": "Old", "field": "src"}], "UC1.1", 8)
    line, remove = manual.current_view(verdict, "UC1.1")
    assert "Fail" in text_of(line) and "field src" in text_of(line) and "Old" in text_of(line)
    assert remove != HIDDEN
    line, remove = manual.current_view(manual.packet_verdict([BULK], "UC1.1", 3), "UC1.1")
    assert "Not reviewed for UC1.1." in text_of(line) and remove == HIDDEN
    line, remove = manual.current_view(None, None)
    assert manual.NO_REQUIREMENT in text_of(line) and remove == HIDDEN


def test_the_popup_footer_has_every_verdict_input():
    text = text_of(manual.popup_footer([{"id": "IP6.1", "title": "t", "protocol": "ipv6"}]))
    for ident in ("manual-pop-reason", "manual-pop-field", "manual-pop-pass", "manual-pop-fail", "manual-pop-flag-as"):
        assert ident in text


def test_a_row_click_no_longer_selects_the_row():
    options = manual._grid().dashGridOptions["rowSelection"]
    assert options["enableClickSelection"] is False and options["checkboxes"] is True
