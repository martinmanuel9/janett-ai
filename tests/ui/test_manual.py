import json

from janett_ai.ui.client import ApiError
from janett_ai.ui.pages import manual
from tests.ui.test_callbacks import FakeClient, text_of


def test_add_verdict_needs_selection():
    verdicts, message = manual.add_verdict([], "UC1.1", [], "pass", "")
    assert verdicts == []
    assert message == "Select one or more packets first."
    assert manual.add_verdict([], "UC1.1", None, "pass", "")[1] == "Select one or more packets first."


def test_add_verdict_needs_requirement():
    verdicts, message = manual.add_verdict([], None, [1], "pass", "")
    assert verdicts == []
    assert message == "Choose a requirement first."


def test_add_verdict_appends_a_pass_and_a_fail():
    old = [{"requirement": "UC1.2", "packets": [9], "verdict": "pass", "reason": "", "field": None}]
    verdicts, message = manual.add_verdict(old, "UC1.1", [1, 2], "fail", "  too long ", "length")
    assert message is None
    assert verdicts == [
        *old,
        {"requirement": "UC1.1", "packets": [1, 2], "verdict": "fail", "reason": "too long", "field": "length"},
    ]
    assert len(old) == 1
    verdicts, message = manual.add_verdict([], "UC1.1", [3], "pass", None)
    assert message is None and verdicts[0]["verdict"] == "pass" and verdicts[0]["reason"] == ""


def test_add_verdict_rejects_a_fail_without_a_reason():
    for reason in ("", "   ", None):
        verdicts, message = manual.add_verdict([], "UC1.1", [1], "fail", reason)
        assert verdicts == [] and message == "Add a reason for the fail."


def test_add_verdict_refuses_a_packet_that_has_a_verdict_for_the_requirement():
    old = [{"requirement": "UC1.1", "packets": [1, 2], "verdict": "pass", "reason": "", "field": None}]
    verdicts, message = manual.add_verdict(old, "UC1.1", [2, 3], "fail", "bad")
    assert verdicts == old and "Packet 2 already marked for UC1.1" in message
    # Another requirement takes its own verdict for the same packet.
    assert manual.add_verdict(old, "UC1.2", [2], "fail", "bad")[1] is None


def test_fail_is_disabled_until_the_reason_has_text():
    assert manual.fail_disabled("  ") is True
    assert manual.fail_disabled("") is True
    assert manual.fail_disabled(None) is True
    assert manual.fail_disabled(" odd ") is False


def test_remove_verdict():
    verdicts = [{"requirement": "a"}, {"requirement": "b"}]
    assert manual.remove_verdict(verdicts, 0) == [{"requirement": "b"}]


def test_verdict_column_values_follow_the_verdicts():
    rows = [{"index": 1}, {"index": 2}, {"index": 3}]
    verdicts = [
        {"requirement": "UC1.1", "packets": [2], "verdict": "fail", "reason": "odd", "field": None},
        {"requirement": "UC1.1", "packets": [3], "verdict": "pass", "reason": "", "field": None},
        {"requirement": "UC1.2", "packets": [1], "verdict": "fail", "reason": "odd", "field": None},
    ]
    marked = manual.rows_with_verdicts(rows, verdicts, "UC1.1")
    assert [r["verdict"] for r in marked] == ["", "Fail", "Pass"]
    assert [r["verdict"] for r in manual.rows_with_verdicts(rows, verdicts[:1], "UC1.1")] == ["", "Fail", ""]
    assert rows == [{"index": 1}, {"index": 2}, {"index": 3}]
    assert manual.with_verdict_column([{"groupId": "header"}])[0]["headerName"] == "Verdict"


def test_an_old_stored_flag_reads_as_a_fail():
    old = [
        {"requirement": "UC1.1", "packets": [4], "note": "odd"},
        {"requirement": "UC1.1", "packets": [5], "note": ""},
    ]
    verdicts = manual.normalize_verdicts(old)
    assert [(v["verdict"], v["reason"]) for v in verdicts] == [("fail", "odd"), ("fail", "No reason recorded")]
    assert "Fail" in text_of(manual.verdicts_view(old)) and "odd" in text_of(manual.verdicts_view(old))
    assert manual.normalize_verdicts(None) == [] and manual.normalize_verdicts(["junk"]) == []
    assert manual.rows_with_verdicts([{"index": 4}], old, "UC1.1")[0]["verdict"] == "Fail"


def test_field_options_list_the_requirements_fields():
    reqs = [{"id": "UC1.1", "fields": ["pdu_type", "length"]}, {"id": "UC1.2"}]
    assert manual.field_options(reqs, "UC1.1") == ["pdu_type", "length"]
    assert manual.field_options(reqs, "UC1.2") == [] and manual.field_options(reqs, None) == []


def test_score_view_explains_your_score():
    score = [{"requirement": "UC1.1", "planted": 2, "detected": 1, "false_alarms": 1, "precision": 0.5, "recall": 0.5}]
    view = manual.score_view(score)
    text = text_of(view)
    assert "You found 1 of the 2 planted faults." in text and "UC1.1" in text
    assert "You raised 1 false alarm, flags that match no planted fault." in text


def test_score_view_without_ground_truth():
    text = text_of(manual.score_view(None))
    assert "This capture has no planted faults, so there's nothing to score against." in text


def test_submit_rounds_seconds():
    client = FakeClient(submit_review={"id": 1, "score": None})
    verdicts = [{"requirement": "UC1.1", "packets": [1], "verdict": "fail", "reason": "odd", "field": "length"}]
    body, alert, session, cleared, review_id = manual.submit(client, {"capture_id": 3, "start": 100.0}, verdicts, 142.2)
    assert alert is None
    # A successful submit clears the session start time and the flags, and names the review for the wizard.
    assert session is None and cleared == [] and review_id == 1
    assert client.calls == [("submit_review", (3, 42, verdicts))]
    assert "no planted faults" in text_of(body) and manual.SUBMITTED in text_of(body)


def test_submitted_note_says_how_to_start_again():
    assert "Start review" in manual.SUBMITTED


def test_submit_error_becomes_alert():
    client = FakeClient(submit_review=ApiError(404, "capture not found"))
    _, alert, session, flags, review_id = manual.submit(client, {"capture_id": 3, "start": 0.0}, [], 1.0)
    assert session is manual.no_update and flags is manual.no_update and review_id is None
    assert "capture not found" in json.dumps(alert.to_plotly_json(), default=lambda o: o.to_plotly_json())


def test_start_review_loads_the_rows():
    rows = [{"index": 4, "src": "a"}, {"index": 7, "src": "b"}]
    client = FakeClient(packets={"rows": rows, "non_dis": 0, "truncated": True})
    session, out, text, alert = manual.start_review(client, 3, "UC1.4", 5.0)
    assert out == rows
    assert session == {"capture_id": 3, "start": 5.0} and alert is None
    assert text == manual.TRUNCATED


def test_submit_goes_to_the_started_capture():
    # The session names the capture that Start review loaded, whatever the dropdown shows now.
    client = FakeClient(submit_review={"id": 1, "score": None})
    manual.submit(client, {"capture_id": 3, "start": 0.0}, [], 1.0)
    assert client.calls[0][1][0] == 3


def test_submit_needs_a_started_review():
    client = FakeClient()
    _, alert, *_ = manual.submit(client, None, [], 1.0)
    assert manual.START_FIRST in text_of(alert)
    assert client.calls == []


def test_start_review_needs_a_use_case_first():
    client = FakeClient()
    *_, alert = manual.start_review(client, 3, None, 5.0)
    assert manual.NO_REQUIREMENT in text_of(alert) and client.calls == []


def test_selected_packets_reads_the_grid_rows():
    assert manual.selected_packets([{"index": 7, "src": "a"}, {"index": 2}]) == [2, 7]
    assert manual.selected_packets(None) == []
    assert manual.selection_text([{"index": 1}]) == "1 packet selected."


def test_verdicts_show_as_chips():
    verdicts = [
        {"requirement": "UC1.4", "packets": [3, 5], "verdict": "fail", "reason": "too long", "field": "length"},
        {"requirement": "UC1.4", "packets": [6], "verdict": "pass", "reason": "", "field": None},
    ]
    text = text_of(manual.verdicts_view(verdicts))
    assert "Fail" in text and "Packets 3, 5" in text and "too long" in text and "Field length" in text
    assert "Pass" in text and "Packet 6" in text
    assert '"type": "manual-remove", "index": 1' in text
    assert manual.NO_VERDICTS in text_of(manual.verdicts_view([]))


def test_resume_review_reloads_the_packets_of_a_review_in_progress():
    data = {"rows": [{"index": 0, "pdu_type": 1}], "truncated": False}
    client = FakeClient(packets=data)
    rows, text, alert, session, flags = manual.resume_review(client, {"capture_id": 3, "start": 1.0}, [], 3)
    assert rows == [{"index": 0, "pdu_type": 1}] and text == "" and alert is manual.no_update
    # The picker shows the same capture, so the review in progress carries on.
    assert session is manual.no_update and flags is manual.no_update
    assert client.calls == [("packets", (3,))]


def test_resume_review_leaves_a_loaded_or_missing_review_alone():
    assert manual.resume_review(FakeClient(), None, []) == (manual.no_update,) * 5
    loaded = [{"index": 0}]
    assert manual.resume_review(FakeClient(), {"capture_id": 3, "start": 1.0}, loaded) == (manual.no_update,) * 5


def test_resume_review_drops_a_review_of_another_capture():
    """The wizard opened the page for a new capture: the old review clears instead of loading the old packets."""
    client = FakeClient()
    rows, text, alert, session, flags = manual.resume_review(client, {"capture_id": 3, "start": 1.0}, [], 7)
    assert client.calls == []
    assert (rows, text, session, flags) == ([], "", None, [])
    assert alert is manual.no_update


def test_a_review_of_another_capture_says_why_the_wizard_stayed():
    from dash import html, no_update

    from janett_ai.ui import wizard as wz

    guided = {**wz.new_state(9, "UC1.4", "both", "mode"), "step": "run", "part": "manual"}
    body, moved = manual.guided_submit(html.Div("score"), guided, 9, 4)
    assert moved["review_id"] == 4 and "didn't move on" not in str(body.to_plotly_json())
    body, moved = manual.guided_submit(html.Div("score"), guided, 3, 4)
    assert moved is no_update
    note = json.dumps(body.to_plotly_json(), default=lambda o: o.to_plotly_json())
    assert "The guided check didn't move on" in note and "capture 3" in note and "capture 9" in note
    # Outside guided mode there's nothing to explain.
    body, moved = manual.guided_submit(html.Div("score"), None, 3, 4)
    assert moved is no_update and "didn't move on" not in str(body.to_plotly_json())


def test_start_review_refuses_a_use_case_of_the_other_protocol():
    client = FakeClient()
    reqs = [{"id": "UC1.4", "protocol": "dis"}, {"id": "IP6.1", "protocol": "ipv6"}]
    *_, alert = manual.start_review(client, 3, "UC1.4", 5.0, reqs, {"3": "ipv6"})
    assert "UC1.4 is a DIS requirement, but this capture is IPv6" in text_of(alert)
    assert client.calls == []


def test_mark_as_shows_only_for_a_labeled_capture_and_wins():
    assert manual.verdict_as_view(4, [4]) == (manual._FLAG_AS_BOX, manual.no_update)
    assert manual.verdict_as_view(5, [4]) == (manual.HIDDEN, None)
    assert manual.verdict_as_view(None, [4]) == (manual.HIDDEN, None)
    assert manual.verdict_requirement("IP6.1", "IP6.3") == "IP6.3"
    assert manual.verdict_requirement("IP6.1", None) == "IP6.1"


def test_score_view_shows_passes_on_clean_and_faulty_packets():
    score = [
        {
            "requirement": "UC1.1",
            "planted": 2,
            "detected": 1,
            "false_alarms": 0,
            "precision": 1.0,
            "recall": 0.5,
            "passed_clean": 4,
            "passed_faulty": 1,
        }
    ]
    text = text_of(manual.score_view(score))
    assert "Passes on clean packets" in text and "Passes on faulty packets" in text
