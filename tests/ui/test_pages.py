"""The app shell, the page registry, and the AI analysis page."""

import dash

from janett_ai.core.provider import FakeChatProvider
from janett_ai.ui import app as ui
from janett_ai.ui import narrate, shell
from janett_ai.ui.client import ApiError
from janett_ai.ui.pages import ai, ai_views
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
    client = FakeClient(
        captures=[], requirements=[REQUIREMENT], models=[{"id": "m", "label": "M", "default": True}], agent_runs=[]
    )
    page = ai.layout(client)
    (canvas,) = _find(page, "WorkflowCanvas")
    assert canvas.active == "capture" and canvas.done == []
    (timeline,) = _find(page, "StepTimeline")
    assert timeline.steps == []
    assert ai_views.NO_RUN_YET in text_of(page)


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
    state = ai_views.run_state(_run(), [REQUIREMENT])
    assert state["active"] is None
    assert state["done"] == ["capture", "skill", "agent"]
    assert ai_views.NO_PROPOSALS in text_of(state["canvas_note"])
    assert "The agent reported no findings." in text_of(state["findings"])
    assert narrate.NO_GROUND_TRUTH in text_of(state["scores"])


def test_scores_only_for_a_done_run():
    score = [{"requirement": "UC1.4", "planted": 2, "detected": 1, "false_alarms": 0, "precision": 1.0, "recall": 0.5}]
    running = ai_views.run_state(_run(status="running", score=score), [REQUIREMENT])
    assert running["running"] and ai_views.NOT_SCORED in text_of(running["scores"])
    assert not _find(running["scores"], "NumberTicker")
    done = ai_views.run_state(_run(score=score), [REQUIREMENT])
    tickers = _find(done["scores"], "NumberTicker")
    assert [t.value for t in tickers] == [50, 100, 0]
    assert "The agent found 1 of the 2 planted faults." in text_of(done["scores"])


def test_failed_run_keeps_the_agent_active_and_says_why():
    state = ai_views.run_state(_run(status="failed", error="Ollama is down"), [REQUIREMENT])
    assert state["active"] == "agent" and not state["running"]
    assert "Ollama is down" in text_of(state["status"])


def test_stage_card_shows_the_actor():
    text = text_of(ai_views.stage_card("verdicts"))
    assert "Code decides" in text and narrate.STAGE_DETAILS["verdicts"]["what"] in text
    assert ai_views.PICK_STAGE in text_of(ai_views.stage_card(None))


def test_ai_page_renders_real_payload(make):  # noqa: F811
    client = make(chat=FakeChatProvider(happy_turns()))
    capture_id = _generate(client, faults=["bad_length"])["id"]
    run = _wait_agent(client, _start_agent(client, capture_id).json()["id"])
    assert run["status"] == "done", run
    requirements = client.get("/requirements").json()
    body = ai_views.run_view(ai_views.run_state(run, requirements))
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
    assert "Stopping" in text_of(ai_views.run_state(run, [REQUIREMENT], stopping=9)["status"])
    assert "Stopping" not in text_of(ai_views.run_state(run, [REQUIREMENT], stopping=8)["status"])


def _page_client(**over):
    base = {"captures": [], "requirements": [REQUIREMENT], "models": [{"id": "m", "label": "M", "default": True}]}
    return FakeClient(**{**base, **over})


def test_ai_page_opens_the_running_run():
    runs = [
        {"id": 5, "status": "running", "requirement_id": "UC1.4", "created": "t"},
        {"id": 4, "status": "done", "requirement_id": "UC1.4", "created": "t"},
    ]
    running = _run(id=5, status="running", steps=[])
    client = _page_client(agent_runs=runs, agent_run=running)
    page = ai.layout(client)
    assert ("agent_run", (5,)) in client.calls
    (beam,) = _find(page, "BorderBeam")
    assert beam.active is True
    (poll,) = [c for c in _find(page, "Interval") if c.id == "agent-poll"]
    assert poll.disabled is False


def test_ai_page_without_a_running_run_starts_empty():
    client = _page_client(agent_runs=[{"id": 4, "status": "done"}])
    page = ai.layout(client)
    assert not [c for c in client.calls if c[0] == "agent_run"]
    assert ai_views.NO_RUN_YET in text_of(page)


def test_start_and_replay_go_to_the_run_url():
    app = ui.create_dash(_page_client(agent_runs=[]))
    for name in ("run_agent", "replay"):
        keys = [k for k, v in app.callback_map.items() if getattr(v.get("callback"), "__name__", "") == name]
        assert keys and "ai-url.pathname" in keys[0], name
    assert ai.run_url(7) == "/runs/7"


def test_selections_survive_navigation():
    from janett_ai.ui import compare
    from janett_ai.ui.pages import manual

    ids = {}
    for root in (manual.layout(), compare.layout(), ai.layout(_page_client(agent_runs=[]))):
        for kind in ("Store", "Dropdown"):
            for c in _find(root, kind):
                ids[c.id] = c
    assert ids["manual-start-time"].storage_type == "session"
    assert ids["manual-flags"].storage_type == "session"
    for ident in ("manual-capture", "manual-requirement", "compare-capture", "agent-capture"):
        assert ids[ident].persistence is True and ids[ident].persistence_type == "session", ident


def test_index_sets_the_theme_before_first_paint():
    app = ui.create_dash(FakeClient())
    head = app.index_string.split("</head>")[0]
    assert 'localStorage.getItem("theme")' in head and "data-theme" in head


def test_debug_mode_makes_no_version_check():
    app = ui.create_dash(FakeClient())
    app.enable_dev_tools(debug=True)
    assert app._dev_tools["disable_version_check"] is True


def test_legacy_pages_render_their_choices_so_a_remembered_capture_survives():
    from janett_ai.ui import compare
    from janett_ai.ui.pages import manual

    capture = {"id": 1, "name": "demo"}
    options, alerts = compare.choices(FakeClient(captures=[capture]))
    assert options == [{"label": "1: demo", "value": 1}] and alerts == []
    (dropdown,) = [d for d in _find(compare.layout(options), "Dropdown") if d.id == "compare-capture"]
    assert dropdown.options == options
    later = {**REQUIREMENT, "id": "UC9", "drafting": "later"}
    captures, requirements, alerts = manual.choices(FakeClient(captures=[capture], requirements=[REQUIREMENT, later]))
    assert captures == options and [r["id"] for r in requirements] == ["UC1.4"] and alerts == []
    (picker,) = [d for d in _find(manual.layout(captures, requirements), "Dropdown") if d.id == "manual-requirement"]
    assert [o["value"] for o in picker.options] == ["UC1.4"]
    _, _, alerts = manual.choices(FakeClient(captures=ApiError(500, "down"), requirements=[]))
    assert "down" in text_of(alerts[0])


# Readable rules, readable packet tables, and the product name


SEED_LENGTH = {
    "id": "SEED-LENGTH",
    "version": 1,
    "title": "Declared length matches the datagram",
    "cites": ["UC1.4"],
    "applies_to": None,
    "kind": "cross_field",
    "params": {"left": "length", "right": "datagram_length"},
    "status": "approved",
    "author": "seed",
}
UC14 = {
    **REQUIREMENT,
    "group": 1,
    "covered_by_janett": False,
    "approved_rules": ["SEED-LENGTH"],
    "fields": ["index", "src", "pdu_type", "length", "datagram_length"],
}


def test_rules_page_reads_as_sentences_and_hides_the_json():
    from janett_ai.ui.pages import rules

    client = FakeClient(requirements=[UC14], rules=[SEED_LENGTH])
    text = text_of(rules.layout(client))
    assert "Declared length (bytes) must equal captured length (bytes)." in text
    assert "all PDUs" in text and "Seed" in text and "Show JSON" in text
    assert '"datagram_length"' not in text and '"params"' not in text
    body, label = rules.toggle_json(client, "SEED-LENGTH", 1, 1)
    assert '\\"right\\": \\"datagram_length\\"' in text_of(body) and label == "Hide JSON"
    assert rules.toggle_json(client, "SEED-LENGTH", 1, 2) == (None, "Show JSON")


def test_rules_filters_by_use_case_status_and_search():
    from janett_ai.ui.pages import rules_views

    other = {**UC14, "id": "UC1.2", "title": "Exercise", "approved_rules": []}
    draft = {**SEED_LENGTH, "id": "AI-x", "status": "draft", "author": "llm", "title": "Odd lengths"}
    reqs, all_rules = [UC14, other], [SEED_LENGTH, draft]
    everything = text_of(rules_views.rules_view(reqs, all_rules))
    assert "UC1.2" in everything and "Draft with AI" in everything
    drafts = text_of(rules_views.rules_view(reqs, all_rules, status="draft"))
    assert "AI-x" in drafts and "SEED-LENGTH" not in drafts and "UC1.2" not in drafts
    found = text_of(rules_views.rules_view(reqs, all_rules, search="captured LENGTH"))
    assert "SEED-LENGTH" in found and "AI-x" in found
    assert "AI-x" not in text_of(rules_views.rules_view(reqs, all_rules, search="seed-len"))
    only = text_of(rules_views.rules_view(reqs, all_rules, use_case="UC1.2"))
    assert "SEED-LENGTH" not in only and rules_views.NO_RULES in only
    assert rules_views.NO_MATCH in text_of(rules_views.rules_view(reqs, all_rules, search="nothing like it"))


def test_retired_rules_hide_until_you_ask_for_them():
    from janett_ai.ui.pages import rules, rules_views

    retired = {**SEED_LENGTH, "id": "OLD", "status": "retired"}
    default = text_of(rules_views.rules_view([UC14], [SEED_LENGTH, retired]))
    assert "SEED-LENGTH" in default and '"OLD' not in default
    shown = text_of(rules_views.rules_view([UC14], [SEED_LENGTH, retired], status="retired"))
    assert "OLD v1" in shown and "No longer runs" in shown and "SEED-LENGTH" not in shown
    assert "OLD v1" in text_of(rules_views.rules_view([UC14], [SEED_LENGTH, retired], status=rules_views.ALL))
    (status,) = [
        d for d in _find(rules.layout(FakeClient(requirements=[UC14], rules=[])), "Dropdown") if d.id == "rules-status"
    ]
    assert status.value == rules_views.CURRENT
    assert "retired" in [o["value"] for o in status.options]


def test_rules_view_hides_replaced_approved_versions():
    from janett_ai.ui.pages import rules_views

    newer = {**SEED_LENGTH, "version": 2}
    text = text_of(rules_views.rules_view([UC14], [SEED_LENGTH, newer]))
    assert '"action": "retire", "rule": "SEED-LENGTH", "version": 2' in text
    assert '"rule": "SEED-LENGTH", "version": 1' not in text


def test_manual_columns_follow_the_use_case():
    from janett_ai.ui.pages import manual

    columns = manual.grid_columns([UC14], "UC1.4", False)
    assert [c["field"] for c in columns] == UC14["fields"]
    assert [c["headerName"] for c in columns][-2:] == ["Declared length (bytes)", "Captured length (bytes)"]
    assert len(manual.grid_columns([UC14], "UC1.4", True)) > len(columns)
    assert [c["field"] for c in manual.grid_columns([UC14], None, False)] == manual.DEFAULT_FIELDS


def test_manual_page_picks_the_use_case_first_and_uses_ag_grid():
    from janett_ai.ui.pages import manual

    page = manual.layout([{"label": "1: demo", "value": 1}], [UC14])
    dropdowns = [d.id for d in _find(page, "Dropdown")]
    assert dropdowns.index("manual-requirement") < dropdowns.index("manual-capture")
    (grid,) = _find(page, "AgGrid")
    assert grid.id == "manual-grid"
    assert grid.dashGridOptions["rowSelection"]["mode"] == "multiRow"
    # The table never highlights planted packets.
    assert getattr(grid, "getRowStyle", None) is None and getattr(grid, "rowClassRules", None) is None


def test_no_dis_conformance_tagline_in_the_ui():
    from pathlib import Path

    root = Path(ui.__file__).parent
    hits = [p for p in root.rglob("*.py") if "DIS conformance" in p.read_text(encoding="utf-8")]
    assert hits == []
    assert "DIS conformance" not in text_of(shell.layout())
