from janett_ai.ui import compare
from janett_ai.ui.client import ApiError
from tests.ui.test_callbacks import FakeClient, text_of

SIDE = {"planted": 2, "detected": 2, "false_alarms": 0, "precision": 1.0, "recall": 1.0}


def _data(**over):
    row = {
        "requirement": "UC1.4",
        "title": "Length",
        "manual": {**SIDE, "seconds": 140, "review_id": 3},
        "ai": None,
        "rules": {**SIDE, "run_id": 4},
    }
    return {"capture_id": 1, "has_ground_truth": True, "rows": [{**row, **over}]}


def test_format_seconds():
    assert compare.format_seconds(140) == "2 min 20 s"
    assert compare.format_seconds(45) == "45 s"
    assert compare.format_seconds(None) == "—"
    assert compare.format_seconds(60.4) == "1 min 0 s"


def test_table_shows_not_run_and_formatted_time():
    text = text_of(compare.comparison_table(_data()))
    assert text.count("Not run") == 1
    assert "2 min 20 s" in text
    assert "100 %" in text
    for heading in ("Manual", "AI agent", "Approved rules", "Recall", "Precision", "Time"):
        assert heading in text
    assert "no planted faults" not in text


def test_table_without_ground_truth_says_so_once():
    data = _data(manual={**dict.fromkeys(SIDE), "seconds": 140, "review_id": 3})
    data["has_ground_truth"] = False
    data["rows"].append({**data["rows"][0], "requirement": "UC1.5"})
    text = text_of(compare.comparison_table(data))
    assert text.count("no planted faults") == 1
    assert "2 min 20 s" in text


def test_render_compare_without_capture_and_on_error():
    body, alert = compare.render_compare(FakeClient(), None)
    assert "Choose a capture" in text_of(body) and alert is compare.no_update
    body, alert = compare.render_compare(FakeClient(compare=ApiError(404, "no capture 9")), 9)
    assert body is compare.no_update and "no capture 9" in text_of(alert)


def test_render_compare_ok():
    client = FakeClient(compare=_data())
    body, alert = compare.render_compare(client, 1)
    assert client.calls == [("compare", (1,))] and alert is compare.no_update
    assert "UC1.4" in text_of(body)


def test_render_compare_refetches_when_the_tab_opens_and_skips_other_tabs():
    client = FakeClient(compare=_data())
    assert compare.render_compare(client, 1, "manual") == (compare.no_update, compare.no_update)
    assert client.calls == []
    body, _ = compare.render_compare(client, 1, "compare")
    assert client.calls == [("compare", (1,))] and "UC1.4" in text_of(body)


def test_compare_body_callback_listens_to_the_tabs():
    from janett_ai.ui import app as ui

    app = ui.create_dash(FakeClient())
    keys = [k for k in app.callback_map if "compare-body.children" in k]
    assert keys
    spec = app.callback_map[keys[0]]
    assert "tabs" in [i["id"] for i in spec["inputs"]]
