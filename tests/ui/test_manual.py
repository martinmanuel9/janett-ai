import json

from janett_ai.ui import manual
from janett_ai.ui.client import ApiError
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


def test_score_table_percentages():
    score = [{"requirement": "UC1.1", "planted": 2, "detected": 1, "false_alarms": 1, "precision": 0.5, "recall": 0.5}]
    text = text_of(manual.score_table(score))
    assert "50 %" in text and "UC1.1" in text


def test_score_table_none_percentage():
    score = [{"requirement": "UC1.1", "planted": 0, "detected": 0, "false_alarms": 1, "precision": 0.0, "recall": None}]
    assert "\\u2014" in text_of(manual.score_table(score))


def test_score_table_without_ground_truth():
    text = text_of(manual.score_table(None))
    assert "This capture has no planted faults, so there's nothing to score against." in text


def test_submit_rounds_seconds():
    client = FakeClient(submit_review={"id": 1, "score": None})
    flags = [{"requirement": "UC1.1", "packets": [1], "note": ""}]
    body, alert = manual.submit(client, {"capture_id": 3, "start": 100.0}, flags, 142.2)
    assert alert is None
    assert client.calls == [("submit_review", (3, 42, flags))]
    assert "no planted faults" in text_of(body)


def test_submit_error_becomes_alert():
    client = FakeClient(submit_review=ApiError(404, "capture not found"))
    _, alert = manual.submit(client, {"capture_id": 3, "start": 0.0}, [], 1.0)
    assert "capture not found" in json.dumps(alert.to_plotly_json(), default=lambda o: o.to_plotly_json())


def test_start_review_rows_carry_ids():
    rows = [{"index": 4, "src": "a"}, {"index": 7, "src": "b"}]
    client = FakeClient(packets={"rows": rows, "non_dis": 0, "truncated": True})
    session, out, text, alert = manual.start_review(client, 3, 5.0)
    assert [r["id"] for r in out] == [4, 7]
    assert session == {"capture_id": 3, "start": 5.0} and alert is None
    assert text == manual.TRUNCATED


def test_submit_goes_to_the_started_capture():
    # The session names the capture that Start review loaded, whatever the dropdown shows now.
    client = FakeClient(submit_review={"id": 1, "score": None})
    manual.submit(client, {"capture_id": 3, "start": 0.0}, [], 1.0)
    assert client.calls[0][1][0] == 3


def test_submit_needs_a_started_review():
    client = FakeClient()
    _, alert = manual.submit(client, None, [], 1.0)
    assert manual.START_FIRST in text_of(alert)
    assert client.calls == []


def test_table_columns_type_integer_fields_numeric():
    types = {c["id"]: c.get("type") for c in manual.table_columns()}
    assert types["exercise_id"] == "numeric"
    assert types["src"] != "numeric"


def test_resume_review_reloads_the_packets_of_a_review_in_progress():
    data = {"rows": [{"index": 0, "pdu_type": 1}], "truncated": False}
    client = FakeClient(packets=data)
    rows, text, alert = manual.resume_review(client, {"capture_id": 3, "start": 1.0}, [])
    assert rows == [{"index": 0, "pdu_type": 1, "id": 0}] and text == "" and alert is manual.no_update
    assert client.calls == [("packets", (3,))]


def test_resume_review_leaves_a_loaded_or_missing_review_alone():
    assert manual.resume_review(FakeClient(), None, []) == (manual.no_update,) * 3
    loaded = [{"index": 0}]
    assert manual.resume_review(FakeClient(), {"capture_id": 3, "start": 1.0}, loaded) == (manual.no_update,) * 3
