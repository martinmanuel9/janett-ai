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
    for path in ("/", "/new", "/ai", "/runs/<run_id>", "/captures", "/manual", "/compare", "/skills", "/rules"):
        assert path in paths, path
    assert paths["/"]["name"] == "Home"
    assert paths["/ai"]["name"] == "AI analysis"


def test_sidebar_order():
    labels = [label for label, _ in shell.NAV]
    assert labels == ["Home", "New check", "Captures", "Manual review", "AI analysis", "Compare", "Skills", "Rules"]


def test_page_of_maps_paths():
    assert shell.page_of("/") == "home"
    assert shell.page_of("/ai") == "ai"
    assert shell.page_of("/runs/4") == "ai"
    assert shell.page_of("/manual") == "manual"
    assert shell.page_of(None) == "home"
    assert shell.nav_classes("/").count(shell._LINK_ACTIVE) == 1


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


# Home


def _requirement(req_id: str, title: str, text: str, hello: str | None = "fault", fields=None) -> dict:
    return {
        "id": req_id,
        "group": 1,
        "title": title,
        "text": text,
        "drafting": "now" if hello else "later",
        "fields": fields or ["index", "src", "pdu_type", "length", "datagram_length"],
        "hello_world": hello,
    }


HOME_REQUIREMENTS = [
    _requirement(
        "UC1.1",
        "Protocol version consistency",
        "The Protocol Version field matches the standard in use, such as 7 for IEEE 1278.1-2012. Later text.",
        fields=["index", "src", "protocol_version"],
    ),
    _requirement("UC1.4", "PDU length accuracy", "The Length field states the true size. More detail here."),
    _requirement("UC2.3", "Entity number reuse rules", "A simulation reuses an Entity Number only later.", hello=None),
]


def _home_client(**over):
    captures = [{"id": i, "name": f"capture {i}", "created": f"2026-11-16 10:0{i}:00"} for i in range(1, 8)]
    runs = [
        {"id": 12, "capture_id": 7, "requirement_id": "UC1.4", "model": "ornith-1.5:9b", "status": "done"},
        {"id": 11, "capture_id": 7, "requirement_id": "UC1.1", "model": "fake:m", "status": "failed"},
    ]
    base = {
        "requirements": HOME_REQUIREMENTS,
        "captures": captures,
        "agent_runs": runs,
        "agent_run": {**runs[0], "score": [{"requirement": "UC1.4", "recall": 0.5, "precision": 1.0}]},
        "skills": [
            {"name": "header-identification", "version": 1, "status": "approved"},
            {"name": "header-identification", "version": 2, "status": "draft"},
        ],
    }
    return FakeClient(**{**base, **over})


def test_home_has_a_hello_world_card_per_use_case():
    from janett_ai.ui.pages import home

    page = home.layout(_home_client())
    cards = [c for c in _find(page, "BentoCard") if str(getattr(c, "id", "")).startswith("hello-")]
    assert [c.name for c in cards] == [r["title"] for r in HOME_REQUIREMENTS]
    uc11, uc14, uc23 = cards
    # The one-line description is the first sentence, even when a number holds a period.
    assert uc11.description == "The Protocol Version field matches the standard in use, such as 7 for IEEE 1278.1-2012."
    assert uc11.eyebrow == "UC1.1"
    assert "Protocol version" in text_of(uc11) and "Declared length (bytes)" in text_of(uc14)
    assert '"#"' not in text_of(uc14)
    tries = [b.id for b in _find(page, "Button") if isinstance(b.id, dict) and b.id.get("type") == "hello-try"]
    assert tries == [{"type": "hello-try", "req": "UC1.1"}, {"type": "hello-try", "req": "UC1.4"}]
    assert home.COMING_LATER in text_of(uc23) and "hello-try" not in text_of(uc23)


def test_first_sentence():
    from janett_ai.ui.pages import home

    assert home.first_sentence("One. Two.") == "One."
    assert home.first_sentence("No period at the end") == "No period at the end"
    assert home.first_sentence("Version 1278.1-2012 counts. Next.") == "Version 1278.1-2012 counts."


def test_try_it_creates_the_hello_world_and_opens_the_wizard():
    from janett_ai.ui.pages import home

    client = FakeClient(hello_world={"id": 9, "name": "Hello world: UC1.4 PDU length accuracy"})
    href, alert = home.try_hello_world(client, "UC1.4")
    assert client.calls == [("hello_world", ("UC1.4",))]
    assert href == "/new?capture=9&usecase=UC1.4&step=mode" and alert is None
    href, alert = home.try_hello_world(FakeClient(hello_world=ApiError(422, "UC2.3 has no hello world yet.")), "UC2.3")
    assert href is home.no_update and "no hello world yet" in text_of(alert)


def test_home_lists_recent_captures_runs_and_skills():
    from janett_ai.ui.pages import home

    client = _home_client()
    page = home.layout(client)
    text = text_of(page)
    assert ("agent_runs", (), {"limit": home.RECENT}) in client.calls
    # The newest five captures, newest first, each opening Compare.
    links = [c.href for c in _find(page, "Link") if (c.href or "").startswith("/compare?capture=")]
    assert links == [f"/compare?capture={i}" for i in (7, 6, 5, 4, 3)]
    # Agent runs link to their page and show the requirement, model, status, and recall.
    runs = [c.href for c in _find(page, "Link") if (c.href or "").startswith("/runs/")]
    assert runs == ["/runs/12", "/runs/11"]
    assert "ornith-1.5:9b" in text and "PDU length accuracy" in text and "Failed" in text
    tickers = _find(page, "NumberTicker")
    assert [t.value for t in tickers] == [50, None]
    # Only the finished run needs its score.
    assert [c for c in client.calls if c[0] == "agent_run"] == [("agent_run", (12,))]
    # Skills show their newest version, and link to the Skills page.
    assert "header-identification" in text and "v2" in text and "Draft" in text
    assert any(getattr(c, "href", None) == "/skills" for c in _find(page, "BentoCard"))
    (canvas,) = _find(page, "WorkflowCanvas")
    assert canvas.nodes == narrate.WORKFLOW_NODES
    for label in ("AI proposes", "Code decides", "You approve"):
        assert label in text
    (new_check,) = [b for b in _find(page, "ShimmerButton") if b.id == "home-new"]
    assert "New check" in text_of(new_check)


def test_home_empty_states_and_errors():
    from janett_ai.ui.pages import home

    empty = text_of(home.layout(_home_client(captures=[], agent_runs=[], skills=[])))
    assert home.NO_CAPTURES in empty and home.NO_RUNS in empty and home.NO_SKILLS in empty
    broken = text_of(home.layout(_home_client(agent_runs=ApiError(0, "could not reach the API"))))
    assert "could not reach the API" in broken and "Hello world" in broken


def test_new_check_placeholder_shows_the_choice():
    from janett_ai.ui.pages import new

    client = FakeClient(
        captures=[{"id": 9, "name": "Hello world: UC1.4 PDU length accuracy"}], requirements=HOME_REQUIREMENTS
    )
    page = new.layout(client, capture="9", usecase="UC1.4", step="mode")
    text = text_of(page)
    assert "Hello world: UC1.4 PDU length accuracy" in text and "PDU length accuracy" in text
    hrefs = {c.href for c in _find(page, "Link")}
    assert {"/manual", "/ai"} <= hrefs
    assert new.NOTHING_CHOSEN in text_of(new.layout(FakeClient(captures=[], requirements=[])))
    assert "No capture 99" in text_of(new.layout(client, capture="99", usecase="UC1.4"))


def test_home_buttons_navigate():
    app = ui.create_dash(_home_client())
    (key,) = [k for k, v in app.callback_map.items() if getattr(v.get("callback"), "__name__", "") == "home_nav"]
    assert "home-url.href" in key


def test_home_skill_rows_link_to_skills_and_show_full_names():
    from janett_ai.ui.pages import home

    page = home.layout(_home_client())
    rows = [c for c in _find(page, "Link") if c.href == "/skills"]
    assert len(rows) == 1 and "header-identification" in text_of(rows[0])
    assert "truncate" not in text_of(rows[0])


def test_home_recall_says_when_the_score_failed_to_load():
    from janett_ai.ui.pages import home

    page = home.layout(_home_client(agent_run=ApiError(500, "boom")))
    assert home.SCORE_FAILED in text_of(page)
    assert narrate.NO_GROUND_TRUTH in text_of(home.layout(_home_client(agent_run={"id": 12, "score": None})))


def test_try_it_disables_the_buttons_while_it_runs():
    app = ui.create_dash(_home_client())
    (spec,) = [c for c in app._callback_list if "home-url.href" in c["output"]]
    assert spec["running"]["running"] == {'{"req":["ALL"],"type":"hello-try"}.disabled': True}
