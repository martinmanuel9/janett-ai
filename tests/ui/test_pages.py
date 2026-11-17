"""The app shell, the page registry, and the AI analysis page."""

import dash

from janett_ai.core.provider import FakeChatProvider
from janett_ai.ui import app as ui
from janett_ai.ui import narrate, shell
from janett_ai.ui.client import ApiError
from janett_ai.ui.pages import ai
from tests.agent_turns import happy_turns
from tests.api.test_app import _generate, _start_agent, _wait_agent, make  # noqa: F401
from tests.ui.test_callbacks import FakeClient, text_of

REQUIREMENT = {"id": "UC1.4", "title": "Length", "text": "The length field matches.", "drafting": "now"}


def _find(node, type_name: str, found: list | None = None) -> list:
    """Collects every component of `type_name` in a layout tree."""
    found = [] if found is None else found
    if type(node).__name__ == type_name:
        found.append(node)
    children = getattr(node, "children", None)
    for child in children if isinstance(children, list | tuple) else [children]:
        if hasattr(child, "to_plotly_json"):
            _find(child, type_name, found)
    return found


def _paths():
    return {p["path_template"] or p["path"]: p for p in dash.page_registry.values()}


def test_pages_registered():
    ui.create_dash(FakeClient())
    paths = _paths()
    for path in ("/", "/ai", "/runs/<run_id>", "/captures", "/manual", "/compare", "/skills", "/rules"):
        assert path in paths, path
    assert paths["/"]["name"] == paths["/ai"]["name"] == "AI analysis"


def test_sidebar_order():
    labels = [label for label, _ in shell.NAV]
    assert labels == ["Captures", "Manual review", "AI analysis", "Compare", "Skills", "Rules"]


def test_page_of_maps_paths():
    assert shell.page_of("/") == "ai"
    assert shell.page_of("/runs/4") == "ai"
    assert shell.page_of("/manual") == "manual"
    assert shell.page_of(None) == "ai"


def test_run_page_missing_run():
    client = FakeClient(agent_run=ApiError(404, "no agent run 999"))
    text = text_of(ai.layout(client, run_id="999"))
    assert "No run 999" in text
    assert '"/ai"' in text


def test_run_page_rejects_a_bad_id():
    assert "No run abc" in text_of(ai.layout(FakeClient(), run_id="abc"))


def test_empty_page_before_any_run():
    client = FakeClient(captures=[], requirements=[REQUIREMENT], models=[{"id": "m", "label": "M", "default": True}])
    page = ai.layout(client)
    (canvas,) = _find(page, "WorkflowCanvas")
    assert canvas.active == "capture" and canvas.done == []
    (timeline,) = _find(page, "StepTimeline")
    assert timeline.steps == []
    assert ai.NO_RUN_YET in text_of(page)


def _run(**over):
    return {
        "id": 4,
        "capture_id": 1,
        "requirement_id": "UC1.4",
        "skill_name": "uc14",
        "skill_version": 1,
        "status": "done",
        "created": "2026-11-16 12:00:00",
        "seconds": 12.0,
        "error": None,
        "summary": "",
        "findings": [],
        "proposed": [],
        "score": None,
        "steps": [],
        **over,
    }


def test_done_run_without_proposals_shows_a_note_not_an_error():
    state = ai.run_state(_run(), [REQUIREMENT])
    assert state["active"] is None
    assert state["done"] == ["capture", "skill", "agent"]
    assert ai.NO_PROPOSALS in text_of(state["canvas_note"])
    assert "The agent reported no findings." in text_of(state["findings"])
    assert narrate.NO_GROUND_TRUTH in text_of(state["scores"])


def test_scores_only_for_a_done_run():
    score = [{"requirement": "UC1.4", "planted": 2, "detected": 1, "false_alarms": 0, "precision": 1.0, "recall": 0.5}]
    running = ai.run_state(_run(status="running", score=score), [REQUIREMENT])
    assert running["running"] and ai.NOT_SCORED in text_of(running["scores"])
    assert not _find(running["scores"], "NumberTicker")
    done = ai.run_state(_run(score=score), [REQUIREMENT])
    tickers = _find(done["scores"], "NumberTicker")
    assert [t.value for t in tickers] == [50, 100, 0]
    assert "The agent found 1 of the 2 planted faults." in text_of(done["scores"])


def test_failed_run_keeps_the_agent_active_and_says_why():
    state = ai.run_state(_run(status="failed", error="Ollama is down"), [REQUIREMENT])
    assert state["active"] == "agent" and not state["running"]
    assert "Ollama is down" in text_of(state["status"])


def test_stage_card_shows_the_actor():
    text = text_of(ai.stage_card("verdicts"))
    assert "Code decides" in text and narrate.STAGE_DETAILS["verdicts"]["what"] in text
    assert ai.PICK_STAGE in text_of(ai.stage_card(None))


def test_ai_page_renders_real_payload(make):  # noqa: F811
    client = make(chat=FakeChatProvider(happy_turns()))
    capture_id = _generate(client, faults=["bad_length"])["id"]
    run = _wait_agent(client, _start_agent(client, capture_id).json()["id"])
    assert run["status"] == "done", run
    requirements = client.get("/requirements").json()
    body = ai.run_view(ai.run_state(run, requirements))
    (timeline,) = _find(body, "StepTimeline")
    assert len(timeline.steps) == len(run["steps"])
    (canvas,) = _find(body, "WorkflowCanvas")
    assert canvas.active == "approval"
    cards = [c for c in _find(body, "Div") if getattr(c, "className", "") and "why-card" in c.className]
    assert len(cards) == 6
    text = text_of(body)
    assert "AI-uc14-len" in text and "Review" in text


def test_status_says_stopping_only_for_the_stopped_run():
    run = _run(id=9, status="running", steps=[])
    assert "Stopping" in text_of(ai.run_state(run, [REQUIREMENT], stopping=9)["status"])
    assert "Stopping" not in text_of(ai.run_state(run, [REQUIREMENT], stopping=8)["status"])
