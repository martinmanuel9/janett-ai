import json

from janett_ai.ui.client import ApiError
from janett_ai.ui.pages import manual
from tests.ui.test_callbacks import FakeClient, text_of


def test_add_flag_needs_selection():
    flags, message = manual.add_flag([], "UC1.1", [], "")
    assert flags == []
    assert message == "Select one or more packets first."
    assert manual.add_flag([], "UC1.1", None, "")[1] == "Select one or more packets first."


def test_add_flag_needs_requirement():
    flags, message = manual.add_flag([], None, [1], "")
    assert flags == []
    assert message == "Choose a requirement first."


def test_add_flag_appends():
    old = [{"requirement": "UC1.2", "packets": [9], "note": ""}]
    flags, message = manual.add_flag(old, "UC1.1", [1, 2], "odd")
    assert message is None
    assert flags == [*old, {"requirement": "UC1.1", "packets": [1, 2], "note": "odd"}]
    assert len(old) == 1


def test_remove_flag():
    flags = [{"requirement": "a"}, {"requirement": "b"}]
    assert manual.remove_flag(flags, 0) == [{"requirement": "b"}]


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
    flags = [{"requirement": "UC1.1", "packets": [1], "note": ""}]
    body, alert, session, cleared, review_id = manual.submit(client, {"capture_id": 3, "start": 100.0}, flags, 142.2)
    assert alert is None
    # A successful submit clears the session start time and the flags, and names the review for the wizard.
    assert session is None and cleared == [] and review_id == 1
    assert client.calls == [("submit_review", (3, 42, flags))]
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


def test_flags_show_as_chips():
    flags = [{"requirement": "UC1.4", "packets": [3, 5], "note": "too long"}]
    view = manual.flags_view(flags)
    text = text_of(view)
    assert "manual-flag" in text and "Packets 3, 5" in text and "too long" in text
    assert '"type": "manual-remove", "index": 0' in text
    assert manual.NO_FLAGS in text_of(manual.flags_view([]))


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


def test_flag_as_shows_only_for_a_labeled_capture_and_wins():
    assert manual.flag_as_view(4, [4]) == (manual._FLAG_AS_BOX, manual.no_update)
    assert manual.flag_as_view(5, [4]) == (manual.HIDDEN, None)
    assert manual.flag_as_view(None, [4]) == (manual.HIDDEN, None)
    assert manual.flag_requirement("IP6.1", "IP6.3") == "IP6.3"
    assert manual.flag_requirement("IP6.1", None) == "IP6.1"
