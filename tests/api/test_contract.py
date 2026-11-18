"""Feeds the API's real payloads into the UI helpers, so a key the UI reads but the API doesn't send fails here."""

from janett_ai.core.provider import FakeChatProvider
from janett_ai.ui import agent, narrate
from janett_ai.ui.pages import ai_views as ai
from janett_ai.ui.pages import compare_views, skills, skills_views
from janett_ai.ui.pages.manual import score_view
from tests.agent_turns import expect, happy_turns
from tests.api.test_app import _generate, _start_agent, _wait_agent, make  # noqa: F401
from tests.ui.test_callbacks import text_of


def _finished_run(client):
    capture_id = _generate(client, faults=["bad_length"])["id"]
    run = _wait_agent(client, _start_agent(client, capture_id).json()["id"])
    assert run["status"] == "done", run
    return capture_id, run


def test_agent_run_payload_renders_in_the_ui(make):  # noqa: F811
    client = make(chat=FakeChatProvider([expect(), *happy_turns()]))
    _, run = _finished_run(client)
    state = ai.run_state(run, client.get("/requirements").json())
    assert "AI-uc14-len" in text_of(state["proposed"])
    assert "AI-uc14-len" in text_of(state["findings"])
    controller = [s for s in run["steps"] if s["kind"] in ("model", "tool", "error")]
    assert len(state["steps"]) > len(controller)
    assert state["steps"][0]["headline"] == "Round 1"
    assert "observer" in state
    assert agent.status_line(run).startswith("Done")
    (button,) = ai.rule_buttons(state["proposed"], "review")
    assert button.id["rule"] == "AI-uc14-len" and button.id["version"] == 1


def test_compare_payload_renders_in_the_ui(make):  # noqa: F811
    client = make(chat=FakeChatProvider([expect(), *happy_turns()]))
    capture_id, _ = _finished_run(client)
    run = client.post("/runs", json={"capture_id": capture_id}).json()
    flag = {"requirement": "UC1.4", "packets": [1], "note": "n"}
    client.post(f"/captures/{capture_id}/manual-reviews", json={"seconds": 30, "flags": [flag]})
    data = client.get(f"/captures/{capture_id}/compare").json()
    text = text_of(compare_views.compare_view(data, "UC1.4"))
    assert "UC1.4" in text and compare_views.HIGHLIGHT in text
    (uc14,) = [r for r in data["rows"] if r["requirement"] == "UC1.4"]
    assert narrate.compare_summary(uc14) in text
    stored = client.get(f"/runs/{run['id']}").json()
    rows = compare_views.results_rows(stored, client.get("/rules").json())
    assert len(rows) == len(stored["verdicts"])
    text_of(compare_views.results_summary(stored))


def test_manual_review_payload_renders_in_the_ui(make):  # noqa: F811
    client = make()
    capture_id = _generate(client, faults=["bad_length"])["id"]
    flag = {"requirement": "UC1.4", "packets": [1], "note": "n"}
    review = client.post(f"/captures/{capture_id}/manual-reviews", json={"seconds": 30, "flags": [flag]}).json()
    assert "UC1.4" in text_of(score_view(review["score"]))


def test_skill_payloads_render_in_the_ui(make):  # noqa: F811
    client = make()
    rows = client.get("/skills").json()
    assert rows and all(skills_views.covers_of(r) for r in rows if r["skill"].get("kind", "protocol") == "protocol")
    detail = client.get(f"/skills/{rows[0]['name']}/{rows[0]['version']}").json()
    assert detail["text"] and skills.action_buttons_disabled(detail["status"])


def test_capture_listing_keeps_the_keys_the_ui_reads_and_adds_the_slice_4_ones(make):  # noqa: F811
    client = make()
    _generate(client, faults=["bad_length"])
    client.post("/captures/hello-world/notebook-example")
    dis, ipv6 = client.get("/captures").json()
    old = {"id", "name", "created", "size", "has_planted"}
    new = {"protocol", "format", "packets", "labeled", "fault_kinds"}
    assert old | new <= set(dis) and old | new <= set(ipv6)
    assert (dis["fault_kinds"], ipv6["fault_kinds"]) == (["bad_length"], [])
    from janett_ai.ui.pages import captures_views

    text_of(captures_views.captures_view([dis, ipv6]))


def test_upload_and_hello_world_responses_keep_their_keys(make):  # noqa: F811
    client = make()
    keys = {"id", "name", "protocol", "format", "datagrams", "packets", "skipped_frames", "non_dis", "labeled"}
    assert keys <= set(_generate(client))
    assert keys | {"planted"} <= set(client.post("/captures/hello-world/UC1.4").json())
    assert keys | {"planted"} <= set(client.post("/captures/hello-world/IP6.1").json())
    assert keys | {"planted"} <= set(client.post("/captures/hello-world/notebook-example").json())


def test_requirement_and_rule_payloads_carry_a_protocol(make):  # noqa: F811
    client = make()
    old = {"id", "group", "title", "text", "drafting", "fields", "hello_world", "covered_by_janett", "approved_rules"}
    assert all(old | {"protocol"} <= set(r) for r in client.get("/requirements").json())
    assert all({"protocol", "critiques"} <= set(r) for r in client.get("/rules").json())


def test_packets_payload_keeps_its_keys(make):  # noqa: F811
    client = make()
    body = client.get(f"/captures/{_generate(client)['id']}/packets").json()
    assert {"rows", "non_dis", "truncated", "protocol", "columns"} <= set(body)


def test_labeled_compare_payload_keeps_the_row_shape(make):  # noqa: F811
    client = make()
    capture_id = client.post("/captures/hello-world/notebook-example").json()["id"]
    client.post("/runs", json={"capture_id": capture_id})
    (row,) = client.get(f"/captures/{capture_id}/compare").json()["rows"]
    assert {"requirement", "title", "manual", "ai", "rules"} <= set(row)
    assert {"planted", "detected", "false_alarms", "precision", "recall", "inconclusive", "run_id"} <= set(row["rules"])


def test_run_verdicts_carry_not_evaluated(make):  # noqa: F811
    client = make()
    run = client.post("/runs", json={"capture_id": _generate(client)["id"]}).json()
    assert all("not_evaluated" in v for v in run["verdicts"])


def test_packet_payload_keeps_the_keys_the_inspector_reads(make):  # noqa: F811
    from janett_ai.ui import inspector

    client = make()
    for capture in (client.post("/captures/hello-world/UC1.4"), client.post("/captures/hello-world/notebook-example")):
        body = client.get(f"/captures/{capture.json()['id']}/packets/0").json()
        assert {"index", "protocol", "sections"} <= set(body)
        for section in body["sections"]:
            assert {"key", "title", "fields", "hex"} <= set(section)
            assert all({"name", "label", "value", "raw"} <= set(f) for f in section["fields"])
        text = text_of(inspector.packet_view(body))
        assert all(s["title"] in text for s in body["sections"])


def test_labeled_compare_and_run_payloads_render_in_the_ui(make):  # noqa: F811
    client = make()
    capture_id = client.post("/captures/hello-world/notebook-example").json()["id"]
    flag = {"requirement": "IP6.1", "packets": [1], "note": "n"}
    client.post(f"/captures/{capture_id}/manual-reviews", json={"seconds": 30, "flags": [flag]})
    run = client.post("/runs", json={"capture_id": capture_id}).json()
    text = text_of(compare_views.compare_view(client.get(f"/captures/{capture_id}/compare").json(), "IP6.1"))
    assert narrate.LABELS_TITLE in text and narrate.LABELS_NOTE in text
    stored = client.get(f"/runs/{run['id']}").json()
    rows = compare_views.results_rows(stored, client.get("/rules").json())
    assert len(rows) == len(stored["verdicts"]) and all("not_evaluated_text" in r for r in rows)
    assert narrate.LABELS_TITLE in text_of(compare_views.results_summary(stored))


def test_a_not_evaluated_verdict_detail_reads_as_a_phrase():
    """The UI reads the evaluator's detail, so a change to its wording fails here."""
    from janett_ai.core.records import fields_for
    from janett_ai.core.rules.evaluate import evaluate
    from janett_ai.core.rules.model import load_seed_rules

    (rule,) = [r for r in load_seed_rules() if r.id == "SEED6-HOP-LIMIT"]
    record = dict.fromkeys(fields_for("ipv6"))
    complete = {**record, "index": 0, "hop_limit": 64}
    for records in ([{**record, "index": 0}], [complete, {**record, "index": 1}]):
        (verdict,) = evaluate([rule], records, protocol="ipv6")
        assert narrate.not_evaluated(verdict.not_evaluated, verdict.detail) == "1 not evaluated (missing hop limit)"
