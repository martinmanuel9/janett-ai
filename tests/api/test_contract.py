"""Feeds the API's real payloads into the UI helpers, so a key the UI reads but the API doesn't send fails here."""

from janett_ai.core.provider import FakeChatProvider
from janett_ai.ui import agent, narrate
from janett_ai.ui.pages import ai_views as ai
from janett_ai.ui.pages import compare_views, skills, skills_views
from janett_ai.ui.pages.manual import score_view
from tests.agent_turns import happy_turns
from tests.api.test_app import _generate, _start_agent, _wait_agent, make  # noqa: F401
from tests.ui.test_callbacks import text_of


def _finished_run(client):
    capture_id = _generate(client, faults=["bad_length"])["id"]
    run = _wait_agent(client, _start_agent(client, capture_id).json()["id"])
    assert run["status"] == "done", run
    return capture_id, run


def test_agent_run_payload_renders_in_the_ui(make):  # noqa: F811
    client = make(chat=FakeChatProvider(happy_turns()))
    _, run = _finished_run(client)
    state = ai.run_state(run, client.get("/requirements").json())
    assert "AI-uc14-len" in text_of(state["proposed"])
    assert "AI-uc14-len" in text_of(state["findings"])
    assert len(state["steps"]) == len(run["steps"])
    assert agent.status_line(run).startswith("Done")
    (button,) = ai.rule_buttons(state["proposed"], "review")
    assert button.id["rule"] == "AI-uc14-len" and button.id["version"] == 1


def test_compare_payload_renders_in_the_ui(make):  # noqa: F811
    client = make(chat=FakeChatProvider(happy_turns()))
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
    assert rows and all(skills_views.covers_of(r) for r in rows)
    detail = client.get(f"/skills/{rows[0]['name']}/{rows[0]['version']}").json()
    assert detail["text"] and skills.action_buttons_disabled(detail["status"])
