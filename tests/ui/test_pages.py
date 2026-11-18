"""The app shell, the page registry, and the AI Enabler page."""

import json

import dash
import httpx
from dash import html

from janett_ai.core.provider import FakeChatProvider
from janett_ai.ui import app as ui
from janett_ai.ui import common, narrate, shell
from janett_ai.ui import wizard as wz
from janett_ai.ui.client import ApiClient, ApiError
from janett_ai.ui.pages import ai, ai_views
from janett_ai.ui.pages import new_check as nc
from tests.agent_turns import expect, happy_turns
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
    for path in (
        "/",
        "/new",
        "/ai",
        "/runs/<run_id>",
        "/captures",
        "/manual",
        "/compare",
        "/policies",
        "/knowledge",
    ):
        assert path in paths, path
    assert paths["/"]["name"] == "Home"
    assert paths["/ai"]["name"] == "AI Enabler"


def test_sidebar_order():
    assert shell.NAV_GROUPS == [
        ("JANETT Module", [("Home", "/"), ("New check", "/new"), ("Captures", "/captures"),
                           ("Manual review", "/manual"), ("Compare", "/compare")]),
        ("AI Enabler", [("AI Enabler", "/ai"), ("RAG Knowledge", "/knowledge"), ("Policies", "/policies")]),
    ]  # fmt: skip
    assert [label for label, _ in shell.NAV] == [
        "Home", "New check", "Captures", "Manual review", "Compare", "AI Enabler", "RAG Knowledge", "Policies",
    ]  # fmt: skip


def test_sidebar_renders_both_headings_in_order():
    text = text_of(shell._sidebar())
    assert 0 <= text.index("JANETT Module") < text.index("Home") < text.index("AI Enabler")
    assert text.index("Compare") < text.index("AI Enabler") < text.index("RAG Knowledge") < text.index("Policies")
    assert "Skills" not in text and "Rules" not in text


def test_old_skills_and_rules_urls_redirect_to_policies():
    client = ui.create_dash(FakeClient()).server.test_client()
    moved = client.get("/skills?skill=x")
    assert moved.status_code == 302 and moved.headers["Location"] == "/policies?tab=skills&skill=x"
    assert client.get("/rules").headers["Location"] == "/policies?tab=rules"
    assert client.get("/rules?protocol=ipv6").headers["Location"] == "/policies?tab=rules&protocol=ipv6"
    assert client.get("/policies?tab=rules").status_code == 200


def test_policies_page_shows_one_tab_at_a_time():
    from janett_ai.ui.pages import policies

    client = FakeClient(requirements=[UC14], rules=[SEED_LENGTH], skills=[])
    skills_tab = text_of(policies.layout(client))
    assert "skills-text" in skills_tab and "rules-body" not in skills_tab
    rules_tab = text_of(policies.layout(client, tab="rules"))
    assert "rules-body" in rules_tab and "skills-text" not in rules_tab


def test_no_ui_copy_says_ai_analysis():
    import pathlib

    root = pathlib.Path(ui.__file__).parent
    hits = [str(p) for p in root.rglob("*.py") if "AI analysis" in p.read_text()]
    assert hits == []


def test_run_page_uses_the_diagram_names():
    text = text_of(ai_views.run_view(ai_views.run_state(_run(), [REQUIREMENT])))
    assert "Planning, Policies, and Execution" in text
    assert "Monitoring, RAG Knowledge, and BAU. Before each round's plan" in text
    assert "AI analysis" not in text


def test_page_of_maps_paths():
    assert shell.page_of is common.page_of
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
    (canvas,) = _find(page, "ArchitectureCanvas")
    assert canvas.active is None and canvas.done == [] and canvas.counts == {}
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
    assert state["done"] == []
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
    assert [t.value for t in tickers] == [50, 100, 0, 0]
    assert "The agent found 1 of the 2 planted faults." in text_of(done["scores"])


def test_failed_run_marks_the_component_and_says_why():
    steps = [
        {
            "step": 1,
            "kind": "component_start",
            "role": "controller",
            "round": 1,
            "component": "rag",
            "content": {"component": "rag"},
        },
    ]
    state = ai_views.run_state(_run(status="failed", error="Ollama is down", steps=steps), [REQUIREMENT])
    assert state["active"] is None and not state["running"]
    assert "Ollama is down" in text_of(state["status"])
    assert "Ollama is down" in text_of(state["canvas_note"])


def _component_step(n, kind, component, content):
    return {"step": n, "kind": kind, "role": "controller", "round": 1, "component": component, "content": content}


FILTER_STEPS = [
    _component_step(1, "evidence", "rag", {"items": [{"id": "p1"}]}),
    _component_step(2, "model", "planning", {"tool_calls": []}),
    _component_step(3, "tool", "rag", {"name": "search_spec", "arguments": {"query": "x"}, "result": {}}),
]


def test_selecting_a_component_filters_the_timeline():
    run = _run(steps=FILTER_STEPS)
    every = ai_views.run_state(run, [REQUIREMENT])
    assert len(every["steps"]) == 3  # the round header, and steps 2 and 3; step 1 is the observer's brief
    rag = ai_views.run_state(run, [REQUIREMENT], component="rag")
    assert [s["key"] for s in rag["steps"]] == ["4:round-1", "4:3"]
    assert "RAG Knowledge" in text_of(rag["timeline_empty"])
    none = ai_views.run_state(run, [REQUIREMENT], component="execution")
    assert none["steps"] == [] and "Execution" in text_of(none["timeline_empty"])


def test_show_run_filters_by_the_selected_component():
    app = ui.create_dash(_page_client(agent_runs=[], agent_run=_run(steps=FILTER_STEPS)))
    (key,) = [k for k, v in app.callback_map.items() if getattr(v.get("callback"), "__name__", "") == "show_run"]
    assert {"id": "ai-canvas", "property": "selected"} in app.callback_map[key]["inputs"]
    show_run = app.callback_map[key]["callback"].__wrapped__
    out = show_run(4, 0, 0, None, 0, "rag", [REQUIREMENT], None)
    assert [s["key"] for s in out[0]] == ["4:round-1", "4:3"]
    # Selecting the component again clears `selected`, which shows every step.
    out = show_run(4, 0, 0, None, 0, None, [REQUIREMENT], None)
    assert len(out[0]) == 3


def test_ai_page_renders_real_payload(make):  # noqa: F811
    client = make(chat=FakeChatProvider([expect(), *happy_turns()]))
    capture_id = _generate(client, faults=["bad_length"])["id"]
    run = _wait_agent(client, _start_agent(client, capture_id).json()["id"])
    assert run["status"] == "done", run
    requirements = client.get("/requirements").json()
    body = ai_views.run_view(ai_views.run_state(run, requirements))
    (timeline,) = [t for t in _find(body, "StepTimeline") if getattr(t, "id", None) == "ai-timeline"]
    controller = [s for s in run["steps"] if s["kind"] in ("model", "tool", "error")]
    # Each round adds a header and, when the controller decided, a decision card.
    assert len(timeline.steps) > len(controller)
    assert timeline.steps[0]["headline"] == "Round 1"
    (canvas,) = _find(body, "ArchitectureCanvas")
    assert canvas.active is None
    assert {"monitoring", "rag", "planning", "policies", "execution"} <= set(canvas.done)
    assert canvas.counts["planning"] == "1 draft" and canvas.counts["execution"].endswith(("trial run", "trial runs"))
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


def test_ai_page_tells_the_wizard_how_its_run_went():
    """The page records its run's outcome, even a run that failed before the page first loaded it."""
    failed = _run(id=5, status="failed", error="connection refused", steps=[])
    page = ai.layout(_page_client(agent_run=failed, agent_runs=[]), run_id="5")
    # Dash doesn't call `follow_run` for a page's first render, so the outcome starts empty and the first poll sets it,
    # even when the run has already ended.
    (outcome,) = [s for s in _find(page, "Store") if s.id == "agent-run-outcome"]
    assert getattr(outcome, "data", None) is None
    (poll,) = [i for i in _find(page, "Interval") if i.id == "agent-poll"]
    assert poll.disabled is False
    assert ai.run_outcome(failed) == {"id": 5, "status": "failed", "error": "connection refused"}
    assert ai.run_outcome(None) is None
    app = ui.create_dash(_page_client(agent_runs=[]))
    (key,) = [k for k, v in app.callback_map.items() if getattr(v.get("callback"), "__name__", "") == "follow_run"]
    assert key.startswith("wizard.data")
    assert [i["id"] for i in app.callback_map[key]["inputs"]] == ["agent-run-outcome"]
    (key,) = [k for k, v in app.callback_map.items() if getattr(v.get("callback"), "__name__", "") == "show_run"]
    assert "agent-run-outcome.data" in key


def test_ai_page_without_a_running_run_starts_empty():
    client = _page_client(agent_runs=[{"id": 4, "status": "done"}])
    page = ai.layout(client)
    assert not [c for c in client.calls if c[0] == "agent_run"]
    assert ai_views.NO_RUN_YET in text_of(page)


def test_start_and_replay_go_to_the_run_url():
    app = ui.create_dash(_page_client(agent_runs=[]))
    for name in ("run_agent", "replay"):
        keys = [k for k, v in app.callback_map.items() if getattr(v.get("callback"), "__name__", "") == name]
        assert keys and "ai-url.href" in keys[0], name
    assert ai.run_url(7) == "/runs/7"


def test_selections_survive_navigation():
    from janett_ai.ui.pages import compare, manual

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
    from janett_ai.ui.pages import compare, manual

    capture = {"id": 1, "name": "demo"}
    options, alerts = compare.choices(FakeClient(captures=[capture]))
    assert options == [{"label": "1: demo", "value": 1}] and alerts == []
    (dropdown,) = [d for d in _find(compare.layout(options), "Dropdown") if d.id == "compare-capture"]
    assert dropdown.options == options
    later = {**REQUIREMENT, "id": "UC9", "drafting": "later"}
    captures, requirements, alerts, protocols, labeled = manual.choices(
        FakeClient(captures=[capture], requirements=[REQUIREMENT, later])
    )
    assert labeled == []
    assert captures == options and [r["id"] for r in requirements] == ["UC1.4"] and alerts == []
    assert protocols == {"1": "dis"}
    (picker,) = [d for d in _find(manual.layout(captures, requirements), "Dropdown") if d.id == "manual-requirement"]
    assert [o["value"] for o in picker.options] == ["UC1.4"]
    _, _, alerts, _, _ = manual.choices(FakeClient(captures=ApiError(500, "down"), requirements=[]))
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

    def leaves(groups):
        return [c for g in groups for c in g["children"]]

    columns = leaves(manual.grid_columns([UC14], "UC1.4", False))
    assert sorted(c["field"] for c in columns) == sorted(UC14["fields"])
    headers = {c["field"]: c["headerName"] for c in columns}
    assert (headers["length"], headers["datagram_length"]) == ("Declared length (bytes)", "Captured length (bytes)")
    assert len(leaves(manual.grid_columns([UC14], "UC1.4", True))) > len(columns)
    assert sorted(c["field"] for c in leaves(manual.grid_columns([UC14], None, False))) == sorted(manual.DEFAULT_FIELDS)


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

    (page,) = [d for d in _find(home.layout(_home_client()), "Div") if getattr(d, "id", None) == "home-hello-dis"]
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
    assert href == "/new?capture=9&usecase=UC1.4&step=mode&source=hello" and alert is None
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
    assert any(getattr(c, "href", None) == "/policies?tab=skills" for c in _find(page, "BentoCard"))
    (canvas,) = _find(page, "ArchitectureCanvas")
    assert canvas.active is None and canvas.done == [] and canvas.counts == {}
    assert not _find(page, "WorkflowCanvas")
    (new_check,) = [b for b in _find(page, "ShimmerButton") if b.id == "home-new"]
    assert "New check" in text_of(new_check)


def test_home_empty_states_and_errors():
    from janett_ai.ui.pages import home

    empty = text_of(home.layout(_home_client(captures=[], agent_runs=[], skills=[])))
    assert home.NO_CAPTURES in empty and home.NO_RUNS in empty and home.NO_SKILLS in empty
    broken = text_of(home.layout(_home_client(agent_runs=ApiError(0, "could not reach the API"))))
    assert "could not reach the API" in broken and "Hello world" in broken


# The New check wizard


def _wizard(**over) -> dict:
    return {**wz.new_state(9, "UC1.4", "both", "mode"), **over}


def test_wizard_walks_every_stop_for_both():
    state = wz.new_state()
    assert state["step"] == "capture" and state["source"] == "hello"
    seen = []
    state = {**state, "capture_id": 9, "requirement_id": "UC1.4", "mode": "both"}
    for _ in range(8):
        seen.append((state["step"], state["part"]))
        state = wz.next_step(state)
    assert seen[:7] == [
        ("capture", None),
        ("usecase", None),
        ("mode", None),
        ("run", "manual"),
        ("run", "ai"),
        ("review", None),
        ("compare", None),
    ]
    # The last stop stays put, and back walks the same path in reverse.
    assert (state["step"], state["part"]) == ("compare", None)
    assert wz.prev_step(wz.prev_step(state))["part"] == "ai"
    assert wz.prev_step(wz.new_state())["step"] == "capture"


def test_wizard_stops_follow_the_mode():
    assert [s for s, _ in wz.stops("manual")] == ["capture", "usecase", "mode", "run", "compare"]
    assert [s for s, _ in wz.stops("ai")] == ["capture", "usecase", "mode", "run", "review", "compare"]
    # Without a mode, the wizard can't go past Mode.
    assert wz.next_step(wz.new_state(9, "UC1.4", step="mode"))["step"] == "mode"
    assert [s["id"] for s in wz.stepper_steps("manual")] == ["capture", "usecase", "mode", "run", "compare"]
    assert len(wz.stepper_steps("both")) == 6


def test_wizard_can_advance_needs_each_steps_choice():
    fresh = wz.new_state()
    # A hello world is the default capture: it's made once the use case is known.
    assert wz.can_advance(fresh, "capture")
    assert not wz.can_advance({**fresh, "source": "existing"}, "capture")
    assert wz.can_advance({**fresh, "source": "existing", "capture_id": 3}, "capture")
    assert not wz.can_advance(fresh, "usecase") and wz.can_advance({**fresh, "requirement_id": "UC1.4"}, "usecase")
    assert not wz.can_advance(wz.new_state(9, "UC1.4"), "mode")
    assert wz.can_advance(wz.new_state(9, "UC1.4", "ai"), "mode")
    assert not wz.can_advance(wz.new_state(None, "UC1.4", "ai"), "mode")
    manual_run = _wizard(step="run", part="manual")
    assert not wz.can_advance(manual_run, "run") and wz.can_advance({**manual_run, "review_id": 4}, "run")
    ai_run = _wizard(step="run", part="ai", review_id=4)
    assert not wz.can_advance(ai_run, "run") and wz.can_advance({**ai_run, "run_id": 5, "run_status": "done"}, "run")
    assert not wz.can_advance(_wizard(step="review"), "review")
    assert wz.can_advance(_wizard(step="review", run_id=5, run_status="done"), "review")
    assert wz.can_advance(_wizard(step="compare"), "compare")


def test_wizard_urls_and_banner_pages():
    assert wz.url_for(_wizard()) == "/new?capture=9&usecase=UC1.4&mode=both&step=mode"
    assert wz.url_for(_wizard(step="run", part="manual")) == "/manual?capture=9&usecase=UC1.4"
    assert wz.url_for(_wizard(step="run", part="ai")) == "/ai?capture=9&usecase=UC1.4"
    assert wz.url_for(_wizard(step="review", run_id=5)) == "/runs/5"
    assert wz.url_for(_wizard(step="compare")) == "/compare?capture=9&usecase=UC1.4"
    assert wz.banner_page(None) is None and wz.banner_page(_wizard()) is None
    assert wz.banner_page(_wizard(step="run", part="manual")) == "manual"
    assert wz.banner_page(_wizard(step="review")) == "ai"
    assert wz.banner_page(_wizard(step="compare")) == "compare"
    assert wz.done_steps(_wizard(step="run", part="ai")) == ["capture", "usecase", "mode"]
    assert wz.done_steps(_wizard(step="review")) == ["capture", "usecase", "mode", "run"]


SKILLS = [
    {"name": "header-identification", "version": 1, "status": "approved", "skill": {"covers": ["UC1.4"]}},
    {"name": "header-identification", "version": 2, "status": "draft", "skill": {"covers": ["UC1.4"]}},
]
WIZARD_REQUIREMENTS = [*HOME_REQUIREMENTS[:2], {**HOME_REQUIREMENTS[2], "drafting": "now"}]


def _new_client(**over):
    base = {
        "captures": [{"id": 9, "name": "Hello world: UC1.4 PDU length accuracy"}],
        "requirements": WIZARD_REQUIREMENTS,
        "skills": SKILLS,
    }
    return FakeClient(**{**base, **over})


def test_new_check_opens_at_mode_from_try_it():
    page = nc.layout(_new_client(), capture="9", usecase="UC1.4", step="mode")
    (state,) = [s.data for s in _find(page, "Store") if s.id == "new-state"]
    assert state["step"] == "mode" and state["capture_id"] == 9 and state["source"] == "existing"
    (stepper,) = _find(page, "Stepper")
    assert stepper.active == "mode" and stepper.done == ["capture", "usecase"]
    text = text_of(page)
    assert "Hello world: UC1.4 PDU length accuracy" in text and "UC1.4  PDU length accuracy" in text
    # Each use case card names the skill that covers it, or says there is none.
    cards = {b.id["req"]: text_of(b) for b in _find(page, "Button") if isinstance(b.id, dict) and "req" in b.id}
    assert list(cards) == ["UC1.1", "UC1.4", "UC2.3"]
    assert "header-identification v1" in cards["UC1.4"] and nc.NO_SKILL in cards["UC1.1"]
    assert nc.NO_HELLO_WORLD in cards["UC2.3"]
    modes = [b.id["mode"] for b in _find(page, "Button") if isinstance(b.id, dict) and "mode" in b.id]
    assert modes == ["manual", "ai", "both"]


def test_new_check_starts_at_capture_and_survives_api_errors():
    page = nc.layout(_new_client(skills=ApiError(0, "could not reach the API")))
    (stepper,) = _find(page, "Stepper")
    assert stepper.active == "capture" and stepper.done == []
    assert "could not reach the API" in text_of(page)
    assert wz.new_state(9)["step"] == "usecase"
    assert wz.new_state(step="nonsense")["step"] == "capture"


def test_new_check_view_highlights_choices_and_hides_other_steps():
    data = {"captures": [], "requirements": WIZARD_REQUIREMENTS}
    ids = {
        "sources": [{"source": s} for s in nc.SOURCES],
        "usecases": [{"req": r["id"]} for r in WIZARD_REQUIREMENTS],
        "modes": [{"mode": m} for m in wz.MODES],
    }
    view = nc.view({**wz.new_state(), "step": "usecase", "requirement_id": "UC1.4"}, data, ids)
    assert view["panels"] == ["hidden", "", "hidden"]
    assert view["usecases"][1] == nc.CHOICE_ON and view["usecases"][0] == nc.CHOICE_IDLE
    # With a hello world as the source, a use case without one can't be picked.
    assert view["usecases_off"] == [False, False, True]
    assert view["next_off"] is False and view["back_off"] is False
    first = nc.view(wz.new_state(), data, ids)
    assert first["sources"][0] == nc.CHOICE_ON and first["back_off"] is True
    assert "Start" in text_of(html_div(nc.view(_wizard(), data, ids)["next"]))


def test_new_check_says_a_labeled_capture_scores_every_ipv6_check():
    ids = {"sources": [], "usecases": [], "modes": []}
    state = {**wz.new_state(7), "step": "usecase", "protocol": "ipv6"}
    labeled = {"captures": [{"id": 7, "name": "Notebook example", "labeled": True}], "requirements": []}
    assert nc.view(state, labeled, ids)["labeled_note"] == nc.LABELED_NOTE_CLASS
    plain = {"captures": [{"id": 7, "name": "Hello world", "labeled": False}], "requirements": []}
    assert nc.view(state, plain, ids)["labeled_note"] == "hidden"
    assert "A check of one requirement can find only the packets that break it." in nc.LABELED_USECASE_NOTE


def test_ai_score_on_a_labeled_capture_says_one_use_case_finds_only_its_packets():
    row = {"requirement": "IP6.*", "planted": 5, "detected": 1, "false_alarms": 0, "recall": 0.2, "precision": 1.0}
    text = text_of(ai_views.scores_view(_run(requirement_id="IP6.1", score=[row])))
    assert "A check of IP6.1 alone can find only the packets that break IP6.1." in text
    planted = {**row, "requirement": "UC1.4"}
    assert "labels cover" not in text_of(ai_views.scores_view(_run(score=[planted])))


def html_div(children):
    return dash.html.Div(children)


def test_new_check_next_on_use_case_makes_the_hello_world():
    # The create call returns no name, so the captures reload for the summary.
    client = FakeClient(hello_world={"id": 12, "datagrams": 10}, captures=[{"id": 12, "name": "Hello world: UC1.4"}])
    state = {**wz.new_state(), "step": "usecase", "requirement_id": "UC1.4"}
    new, data, alert, wizard, _ = nc.update(client, state, {"captures": []}, "new-next", 1, [])
    assert [c[0] for c in client.calls] == ["hello_world", "captures"]
    assert data["captures"] == [{"id": 12, "name": "Hello world: UC1.4"}]
    assert new["step"] == "mode" and new["capture_id"] == 12 and new["hello_for"] == "UC1.4"
    assert data["captures"][0]["id"] == 12 and alert is None and wizard is nc.no_update
    # Back on the same use case, Next doesn't make a second one.
    again = FakeClient()
    nc.update(again, {**new, "step": "usecase"}, data, "new-next", 2, [])
    assert again.calls == []
    # A different use case drops the old hello world.
    assert nc.choose(new, "usecase", "UC1.1")["capture_id"] is None
    failed = FakeClient(hello_world=ApiError(422, "UC2.3 has no hello world yet."))
    new, _, alert, *_ = nc.update(failed, {**state, "requirement_id": "UC2.3"}, {"captures": []}, "new-next", 1, [])
    assert new is nc.no_update and "no hello world yet" in text_of(alert)


def test_new_check_start_saves_the_wizard_and_opens_the_run():
    new, _, alert, wizard, href = nc.update(FakeClient(), _wizard(), {}, "new-next", 1, [])
    assert new is nc.no_update and alert is None
    assert (wizard["step"], wizard["part"], wizard["mode"]) == ("run", "manual", "both")
    assert href == "/manual?capture=9&usecase=UC1.4"
    _, _, _, wizard, href = nc.update(FakeClient(), _wizard(mode="ai"), {}, "new-next", 1, [])
    assert wizard["part"] == "ai" and href == "/ai?capture=9&usecase=UC1.4"
    # Next does nothing until the step has what it needs.
    assert nc.update(FakeClient(), _wizard(mode=None), {}, "new-next", 1, []) == (nc.no_update,) * 5


def test_new_check_choices_generate_and_stepper():
    state = wz.new_state()
    picked, *_ = nc.update(FakeClient(), state, {}, {"type": "new-source", "source": "existing"}, 1, [], 9)
    assert picked["source"] == "existing" and picked["capture_id"] == 9
    chosen, *_ = nc.update(FakeClient(), state, {}, "new-capture", 4, [])
    assert chosen["capture_id"] == 4
    moded, *_ = nc.update(FakeClient(), _wizard(), {}, {"type": "new-mode", "mode": "ai"}, 1, [])
    assert moded["mode"] == "ai"
    _, _, alert, *_ = nc.update(FakeClient(), state, {}, "new-generate", 1, [])
    assert nc.GENERATE_FIRST in text_of(alert)
    client = FakeClient(generate={"id": 5}, captures=ApiError(0, "down"))
    made, data, alert, *_ = nc.update(client, state, {"captures": []}, "new-generate", 1, ["bad_length"])
    assert client.calls[0] == ("generate", (["bad_length"],))
    # A failed reload still lists the new capture, by its ID.
    assert data["captures"] == [{"id": 5, "name": "Capture 5", "protocol": "dis"}]
    assert made["capture_id"] == 5 and made["source"] == "generate" and data["captures"][0]["id"] == 5
    # The stepper goes back to a done step, and ignores the others.
    back, *_ = nc.update(FakeClient(), _wizard(), {}, "new-stepper", "capture", [])
    assert back["step"] == "capture"
    assert nc.update(FakeClient(), _wizard(), {}, "new-stepper", "run", []) == (nc.no_update,) * 5
    assert nc.update(FakeClient(), _wizard(), {}, "new-back", 1, [])[0]["step"] == "usecase"


def test_wizard_records_the_review_and_the_run():
    manual_run = _wizard(step="run", part="manual")
    assert wz.record_review(manual_run, 9, 4)["review_id"] == 4
    assert wz.record_review(None, 9, 4) is nc.no_update
    assert wz.record_review(_wizard(step="run", part="ai"), 9, 4) is nc.no_update
    # A review of another capture never pairs with the wizard's use case.
    assert wz.record_review(manual_run, 3, 4) is nc.no_update
    ai_run = _wizard(step="run", part="ai", review_id=4)
    recorded = wz.record_run(ai_run, 9, "UC1.4", 5)
    assert recorded["run_id"] == 5 and recorded["review_id"] == 4
    assert wz.record_run(manual_run, 9, "UC1.4", 5) is nc.no_update
    # A run that fails at once is recorded as failed, with its error.
    failed = wz.record_run(ai_run, 9, "UC1.4", 5, "failed", "connection refused")
    assert failed["run_status"] == "failed" and failed["run_error"] == "connection refused"


def test_guided_banner_follows_the_runs_outcome():
    """A failed or stopped run must not read as still going, and Next step turns on only when it's done."""
    started = wz.record_run(_wizard(step="run", part="ai"), 9, "UC1.4", 5)
    assert started["run_status"] == "running"
    assert "on it" in wz.banner_text(started) and not wz.can_advance(started, "run")
    failed = wz.record_run_status(started, {"id": 5, "status": "failed", "error": "connection refused"})
    assert failed["run_status"] == "failed" and failed["run_error"] == "connection refused"
    text = wz.banner_text(failed)
    assert text.startswith("The run failed: connection refused.") and "Run agent again" in text
    assert "on it" not in text and not wz.can_advance(failed, "run")
    stopped = wz.record_run_status(started, {"id": 5, "status": "stopped", "error": None})
    assert "stopped" in wz.banner_text(stopped) and not wz.can_advance(stopped, "run")
    done = wz.record_run_status(started, {"id": 5, "status": "done"})
    assert "Next step" in wz.banner_text(done) and wz.can_advance(done, "run")
    assert not wz.can_advance({**done, "step": "review", "run_status": "failed"}, "review")
    # Nothing changes for another run, an unchanged status, or outside guided mode.
    assert wz.record_run_status(started, {"id": 6, "status": "failed"}) is nc.no_update
    assert wz.record_run_status(started, {"id": 5, "status": "running"}) is nc.no_update
    assert wz.record_run_status(None, {"id": 5, "status": "failed"}) is nc.no_update
    assert wz.record_run_status(_wizard(step="compare", run_id=5), {"id": 5, "status": "failed"}) is nc.no_update
    # A long error is cut short, on its first line.
    long = wz.record_run_status(started, {"id": 5, "status": "failed", "error": "x" * 300 + "\nmore"})
    reason = wz.banner_text(long).split(": ", 1)[1].split(". Check", 1)[0]
    assert len(reason) < 160 and "more" not in reason
    # Replaying a finished run records its status at once.
    assert wz.record_run(_wizard(step="run", part="ai"), 9, "UC1.4", 7, "done")["run_status"] == "done"


def test_wizard_follows_a_run_on_another_capture_or_use_case():
    ai_run = _wizard(step="run", part="ai", review_id=4)
    moved = wz.record_run(ai_run, 3, "UC1.4", 5)
    # The run's pair is adopted, and the review of the old pair is dropped, so Compare stays consistent.
    assert (moved["capture_id"], moved["requirement_id"], moved["run_id"]) == (3, "UC1.4", 5)
    assert moved["review_id"] is None
    other = wz.record_run(ai_run, 9, "UC1.1", 6)
    assert other["requirement_id"] == "UC1.1" and other["review_id"] is None


def test_guided_banner_shows_on_the_stops_page_only():
    manual_run = _wizard(step="run", part="manual")
    hidden = wz.banner_props("/ai", manual_run)
    assert hidden[0] == "hidden"
    assert wz.banner_props("/manual", None)[0] == "hidden"
    shown = wz.banner_props("/manual", manual_run)
    assert shown[0] == wz.BANNER_ON and shown[2] == "run" and shown[6] is True
    assert "Submit review" in shown[4]
    assert wz.banner_props("/runs/5", _wizard(step="review", run_id=5))[0] == wz.BANNER_ON
    assert wz.banner_props("/compare", _wizard(step="compare"))[5] == "Finish"


def test_guided_banner_moves_the_wizard():
    manual_run = _wizard(step="run", part="manual", review_id=4)
    moved, href = wz.banner_action(manual_run, "wizard-next", 1, "/manual?capture=9&usecase=UC1.4")
    assert (moved["step"], moved["part"]) == ("run", "ai") and href == "/ai?capture=9&usecase=UC1.4"
    # Run to Review stays on the run's page, so there's nothing to open.
    moved, href = wz.banner_action(
        _wizard(step="run", part="ai", run_id=5, run_status="done"), "wizard-next", 1, "/runs/5"
    )
    assert moved["step"] == "review" and href is nc.no_update
    moved, href = wz.banner_action(manual_run, "wizard-back", 1, "/manual")
    assert moved["step"] == "mode" and href == "/new?capture=9&usecase=UC1.4&mode=both&step=mode"
    assert wz.banner_action(_wizard(step="run", part="manual"), "wizard-next", 1, "/manual") == (
        nc.no_update,
        nc.no_update,
    )
    assert wz.banner_action(_wizard(step="compare"), "wizard-next", 1, "/compare")[0] is None
    assert wz.banner_action(manual_run, "wizard-exit", 1, "/manual")[0] is None
    moved, href = wz.banner_action(manual_run, "wizard-stepper", "usecase", "/manual")
    assert moved["step"] == "usecase" and href.startswith("/new?")


def test_guided_pages_preselect_the_capture_and_use_case():
    from janett_ai.ui.pages import compare, manual

    client = FakeClient(captures=[{"id": 9, "name": "hello"}], requirements=[UC14])
    page = manual.page_layout(client, capture="9", usecase="UC1.4")
    values = {d.id: d.value for d in _find(page, "Dropdown")}
    assert values == {"manual-requirement": "UC1.4", "manual-capture": 9, "manual-flag-as": None, "manual-field": None}
    assert UC14["text"] in text_of(page)
    # An unknown choice is ignored rather than shown as a bad value.
    values = {d.id: d.value for d in _find(manual.page_layout(client, capture="77", usecase="UC9"), "Dropdown")}
    assert values == {"manual-requirement": None, "manual-capture": None, "manual-flag-as": None, "manual-field": None}
    (picker,) = [
        d
        for d in _find(compare.layout([{"label": "9: hello", "value": 9}], 9), "Dropdown")
        if d.id == "compare-capture"
    ]
    assert picker.value == 9
    ai_client = _page_client(captures=[{"id": 9, "name": "hello"}], requirements=[REQUIREMENT])
    page = ai.layout(ai_client, capture="9", usecase="UC1.4")
    values = {d.id: d.value for d in _find(page, "Dropdown")}
    assert values["agent-capture"] == 9 and values["agent-requirement"] == "UC1.4"
    # The wizard's own choice wins over opening a run that happens to be running.
    assert "agent_runs" not in [c[0] for c in ai_client.calls]


def test_shell_keeps_the_wizard_in_a_session_store_and_wires_the_banner():
    root = shell.layout()
    (store,) = [s for s in _find(root, "Store") if s.id == "wizard"]
    assert store.storage_type == "session"
    assert [s.id for s in _find(root, "Stepper")] == ["wizard-stepper"]
    app = ui.create_dash(FakeClient())
    writers = [k for k in app.callback_map if "wizard.data" in k]
    # The banner, /new's Start, Manual review's submit, Home's buttons, and AI Enabler's Run agent, replay,
    # and run outcome.
    assert len(writers) == 7


def test_home_buttons_navigate():
    app = ui.create_dash(_home_client())
    (key,) = [k for k, v in app.callback_map.items() if getattr(v.get("callback"), "__name__", "") == "home_nav"]
    assert "home-url.href" in key and "wizard.data" in key


def test_home_buttons_clear_an_abandoned_wizard():
    """An abandoned wizard's guided banner must not come back after New check or Try it."""
    from janett_ai.ui.pages import home

    assert home.navigate(FakeClient(), "home-new") == ("/new", None, None)
    href, alert, wizard = home.navigate(FakeClient(hello_world={"id": 9}), {"type": "hello-try", "req": "UC1.4"})
    assert href.startswith("/new?") and alert is None and wizard is None
    failed = FakeClient(hello_world=ApiError(422, "UC2.3 has no hello world yet."))
    href, alert, wizard = home.navigate(failed, {"type": "hello-try", "req": "UC2.3"})
    assert href is home.no_update and wizard is home.no_update and alert is not None


def test_try_it_then_another_use_case_drops_the_hello_world():
    """Home, Try it, Back, and another use case must not keep the first use case's hello world."""
    page = nc.layout(_new_client(), capture="9", usecase="UC1.4", step="mode", source="hello")
    (state,) = [s.data for s in _find(page, "Store") if s.id == "new-state"]
    assert state["source"] == "hello" and state["hello_for"] == "UC1.4" and state["capture_id"] == 9
    back, *_ = nc.update(FakeClient(), state, {}, "new-back", 1, [])
    assert back["step"] == "usecase"
    other, *_ = nc.update(FakeClient(), back, {}, {"type": "new-usecase", "req": "UC1.1"}, 1, [])
    assert other["capture_id"] is None and other["hello_for"] is None and other["source"] == "hello"
    # The same use case keeps it.
    same, *_ = nc.update(FakeClient(), back, {}, {"type": "new-usecase", "req": "UC1.4"}, 1, [])
    assert same["capture_id"] == 9
    # Going back to /new from a later step keeps the source.
    assert "source=hello" in wz.url_for({**state, "mode": "both", "step": "mode"})
    assert "source" not in wz.url_for(_wizard())


def test_home_skill_rows_link_to_skills_and_show_full_names():
    from janett_ai.ui.pages import home

    page = home.layout(_home_client())
    rows = [c for c in _find(page, "Link") if c.href == "/policies?tab=skills"]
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


def test_guided_banner_update_follows_the_page_it_opens():
    manual_run = _wizard(step="run", part="manual", review_id=4)
    wizard, href, banner_class, *_ = wz.banner_update("wizard-next", None, manual_run, "/manual", "?capture=9")
    assert wizard["part"] == "ai" and href.startswith("/ai?") and banner_class == wz.BANNER_ON
    wizard, href, banner_class, *_ = wz.banner_update("wizard", None, manual_run, "/rules", "")
    assert wizard is nc.no_update and href is nc.no_update and banner_class == "hidden"


def test_steppers_set_and_read_active_in_one_callback():
    """A stepper's clicks and its current step share one callback, so the callback graph has no cycle."""
    app = ui.create_dash(FakeClient())
    for stepper in ("new-stepper", "wizard-stepper"):
        readers = [k for k, v in app.callback_map.items() if any(i["id"] == stepper for i in v["inputs"])]
        writers = [k for k in app.callback_map if f"{stepper}.active" in k]
        assert readers == writers and len(readers) == 1, stepper


def test_new_check_opens_on_its_step_without_waiting_for_a_callback():
    page = nc.layout(_new_client(), capture="9", usecase="UC1.4", step="mode")
    panels = {s.id: s.className for s in _find(page, "Section") if str(getattr(s, "id", "")).startswith("new-panel-")}
    assert panels == {"new-panel-capture": "hidden", "new-panel-usecase": "hidden", "new-panel-mode": ""}
    (start,) = [b for b in _find(page, "Button") if b.id == "new-next"]
    assert start.disabled is True and "Start" in text_of(start)
    fresh = nc.layout(_new_client())
    (hello,) = [b for b in _find(fresh, "Button") if b.id == {"type": "new-source", "source": "hello"}]
    assert hello.className == nc.CHOICE_ON
    (uc23,) = [b for b in _find(fresh, "Button") if b.id == {"type": "new-usecase", "req": "UC2.3"}]
    assert uc23.disabled is True


def test_guided_banner_stays_on_a_run_page_that_keeps_its_query():
    moved, href = wz.banner_action(
        _wizard(step="run", part="ai", run_id=5, run_status="done"), "wizard-next", 1, "/runs/5?capture=9"
    )
    assert moved["step"] == "review" and href is nc.no_update


def test_captures_view_groups_cards_and_links_to_the_screens():
    from janett_ai.ui.pages import captures_views

    captures = [
        {"id": 1, "name": "Hello world: UC1.4 PDU length accuracy", "created": "t1", "size": 2048, "has_planted": True},
        {"id": 2, "name": "generated-seed7-bad_length-exercise_zero", "created": "t2", "size": 50, "has_planted": True},
        {"id": 3, "name": "mine.pcap", "created": "t3", "size": 3 * 1024 * 1024, "has_planted": False},
    ]
    text = text_of(captures_views.captures_view(captures))
    for expected in (
        "Hello world captures",
        "Generated captures",
        "Uploaded captures",
        "UC1.4",
        "PDU length accuracy",
        "Wrong declared length",
        "Exercise ID of zero",
        "2.0 KB",
        "3.0 MB",
        "/manual?capture=2",
        "/ai?capture=2",
        "/compare?capture=3",
    ):
        assert expected in text
    assert captures_views.NO_CAPTURES in text_of(captures_views.captures_view([]))


def test_proposed_rule_status_is_capitalized():
    """Home, Rules, and Skills show statuses in sentence case, so the AI page does too."""
    rule = {"id": "AI-x", "version": 1, "status": "approved", "title": "t", "kind": "field", "params": {}}
    spans = [s.children for s in _find(ai_views.proposed_view(_run(proposed=[rule])), "Span")]
    assert "Approved" in spans and "approved" not in spans


def test_new_check_always_rerenders_next_after_a_busy_action():
    """`running=` turns Next back on when the callback ends, so the state must go out to re-render it."""
    state = {**wz.new_state(), "source": "generate"}
    data = {"captures": [], "requirements": WIZARD_REQUIREMENTS}
    # Generate capture with no faults changes nothing but shows an alert; Next must stay off.
    out = nc.respond(FakeClient(), "new-generate", 1, state, data, [], None)
    assert out[0] == state and nc.GENERATE_FIRST in text_of(out[2])
    assert nc.view(out[0], data, {"sources": [], "usecases": [], "modes": []})["next_off"] is True
    blocked = {**state, "source": "existing"}
    out = nc.respond(FakeClient(), "new-next", 1, blocked, data, [], None)
    assert out[0] == blocked
    # A click that isn't one, as when a button is created, still sends the state.
    assert nc.respond(FakeClient(), "new-next", 0, blocked, data, [], None)[0] == blocked
    assert len(out) == 9


def test_ai_pickers_persist_but_a_run_shows_its_own_choice():
    """Both pickers remember your choice on /ai; on /runs/<id> the run's capture and use case win."""
    page = ai.layout(_page_client(agent_runs=[]))
    pickers = {d.id: d for d in _find(page, "Dropdown") if d.id in ("agent-capture", "agent-requirement")}
    assert all(d.persistence is True and d.persistence_type == "session" for d in pickers.values())
    run = _run(id=5, capture_id=1, requirement_id="UC1.4")
    client = _page_client(captures=[{"id": 1, "name": "c"}], agent_run=run, agent_runs=[])
    page = ai.layout(client, run_id="5")
    pickers = {d.id: d for d in _find(page, "Dropdown") if d.id in ("agent-capture", "agent-requirement")}
    assert pickers["agent-capture"].value == 1 and pickers["agent-requirement"].value == "UC1.4"
    assert not any(d.persistence for d in pickers.values())


def test_replaying_a_run_in_guided_mode_records_it():
    ai_run = _wizard(step="run", part="ai")
    client = FakeClient(agent_run=_run(id=4, capture_id=9, requirement_id="UC1.4", status="done"))
    href, wizard = ai.replay_run(client, ai_run, 4)
    assert href == "/runs/4" and wizard["run_id"] == 4 and wizard["run_status"] == "done"
    # Outside guided mode, replay only opens the run, with no extra call.
    quiet = FakeClient()
    assert ai.replay_run(quiet, None, 4) == ("/runs/4", ai.no_update) and quiet.calls == []
    assert ai.replay_run(FakeClient(), ai_run, None) == (ai.no_update, ai.no_update)
    # A run that can't load still opens; its page says what went wrong.
    broken = FakeClient(agent_run=ApiError(0, "down"))
    assert ai.replay_run(broken, ai_run, 4) == ("/runs/4", ai.no_update)


# IPv6 on every screen


def _ipv6_requirement(req_id: str, title: str, fields: list[str]) -> dict:
    return {
        "id": req_id,
        "group": 8,
        "title": title,
        "text": f"{title}. More detail.",
        "drafting": "now",
        "fields": ["index", "src", *fields],
        "hello_world": "fault",
        "protocol": "ipv6",
    }


IPV6_REQUIREMENTS = [
    _ipv6_requirement("IP6.1", "IP version is 6", ["version"]),
    _ipv6_requirement("IP6.2", "Header field widths", ["traffic_class", "flow_label", "hop_limit"]),
    _ipv6_requirement("IP6.3", "Source address is not multicast", ["src_is_multicast"]),
    _ipv6_requirement("IP6.4", "Payload length matches the payload", ["payload_length", "captured_payload_length"]),
    _ipv6_requirement("IP6.5", "Next header matches the upper-layer protocol", ["final_next_header", "upper_protocol"]),
]


def _hello_cards(grid) -> list:
    return [c for c in _find(grid, "BentoCard") if str(getattr(c, "id", "")).startswith("hello-")]


def test_home_switches_to_ipv6_cards_from_the_query_string():
    from janett_ai.ui.pages import home

    client = _home_client(requirements=[*HOME_REQUIREMENTS, *IPV6_REQUIREMENTS])
    page = home.layout(client, protocol="ipv6")
    (switch,) = [c for c in _find(page, "RadioItems") if c.id == "home-protocol"]
    # A page opened from the query string doesn't replay the remembered choice, so the query wins.
    assert switch.value == "ipv6" and not switch.persistence
    assert [o["label"] for o in switch.options] == ["DIS", "IPv6"]
    grids = {g.id: g for g in _find(page, "Div") if str(getattr(g, "id", "")).startswith("home-hello-")}
    assert "hidden" in grids["home-hello-dis"].className and "hidden" not in grids["home-hello-ipv6"].className
    cards = _hello_cards(grids["home-hello-ipv6"])
    assert [c.eyebrow for c in cards] == ["IP6.1", "IP6.2", "IP6.3", "IP6.4", "IP6.5", "Notebook"]
    notebook = cards[-1]
    assert notebook.name == "Notebook example"
    assert notebook.description == "10 labeled packets from the AI-Enabled JANETT IPv6 notebook"
    assert "Hop limit" in text_of(cards[1]) and "Source is multicast" in text_of(cards[2])
    assert [c.eyebrow for c in _hello_cards(grids["home-hello-dis"])] == ["UC1.1", "UC1.4", "UC2.3"]
    # Without the query string, DIS shows, and the switch remembers your choice for the session.
    plain = home.layout(client)
    (switch,) = [c for c in _find(plain, "RadioItems") if c.id == "home-protocol"]
    assert switch.value == "dis" and switch.persistence is True
    dis_class, ipv6_class = home.protocol_classes("dis")
    assert "hidden" not in dis_class and "hidden" in ipv6_class


def test_home_notebook_example_opens_the_wizard_at_the_use_case():
    from janett_ai.ui.pages import home

    client = FakeClient(hello_world={"id": 21})
    href, alert = home.try_hello_world(client, "notebook-example")
    assert client.calls == [("hello_world", ("notebook-example",))]
    assert alert is None and href == "/new?capture=21&step=usecase"
    href, _ = home.try_hello_world(FakeClient(hello_world={"id": 22}), "IP6.3")
    assert href == "/new?capture=22&usecase=IP6.3&step=mode&source=hello"
    # New check carries the switch's protocol into the wizard.
    assert home.navigate(FakeClient(), "home-new", "ipv6") == ("/new?protocol=ipv6", None, None)


def test_captures_cards_show_protocol_packets_faults_and_format():
    from janett_ai.ui.pages import captures_views

    captures = [
        {
            "id": 7,
            "name": "Hello world: notebook example",
            "created": "t1",
            "size": 900,
            "has_planted": False,
            "protocol": "ipv6",
            "format": "csv",
            "packets": 10,
            "labeled": True,
            "fault_kinds": [],
        },
        {
            "id": 8,
            "name": "Hello world: IP6.3 Source address is not multicast",
            "created": "t2",
            "size": 1200,
            "has_planted": True,
            "protocol": "ipv6",
            "format": "pcap",
            "packets": 12,
            "labeled": False,
            "fault_kinds": ["multicast_source"],
        },
        {
            "id": 9,
            "name": "generated-seed7-bad_length",
            "created": "t3",
            "size": 50,
            "has_planted": True,
            "protocol": "dis",
            "format": "pcap",
            "packets": 20,
            "labeled": False,
            "fault_kinds": ["bad_length"],
        },
    ]
    cards = {c["id"]: text_of(captures_views.capture_card(c)) for c in captures}
    for expected in ("IPv6", "Labeled", "CSV", "10 packets", "Notebook example"):
        assert expected in cards[7], expected
    assert "Multicast source address" in cards[8] and "12 packets" in cards[8] and "IP6.3" in cards[8]
    assert '"DIS"' in cards[9] and "Wrong declared length" in cards[9] and "pcap" in cards[9]


def test_captures_upload_picks_a_protocol_and_takes_csv_only_for_ipv6():
    import base64

    from janett_ai.ui.pages import captures

    page = captures.layout()
    (choice,) = [c for c in _find(page, "RadioItems") if c.id == "upload-protocol"]
    assert choice.value == "dis"
    assert captures.upload_accept("dis") == ".pcap,.cap"
    assert captures.upload_accept("ipv6") == ".pcap,.cap,.csv"
    data = "data:text/csv;base64," + base64.b64encode(b"a,b").decode()
    client = FakeClient(upload={"id": 3})
    assert captures.upload_capture(client, data, "demo.csv", "ipv6") == (3, None)
    assert client.calls == [("upload", ("demo.csv", b"a,b", "ipv6"))]
    refused = FakeClient()
    capture_id, alert = captures.upload_capture(refused, data, "demo.csv", "dis")
    assert capture_id is None and refused.calls == [] and "IPv6" in text_of(alert)


def test_new_check_asks_for_the_protocol_first_and_filters_by_it():
    reqs = [*WIZARD_REQUIREMENTS, *IPV6_REQUIREMENTS]
    captures = [
        {"id": 9, "name": "Hello world: UC1.4 PDU length accuracy", "protocol": "dis"},
        {"id": 10, "name": "Hello world: notebook example", "protocol": "ipv6"},
    ]
    page = nc.layout(_new_client(requirements=reqs, captures=captures), protocol="ipv6")
    (state,) = [s.data for s in _find(page, "Store") if s.id == "new-state"]
    assert state["protocol"] == "ipv6"
    buttons = [b for b in _find(page, "Button") if isinstance(b.id, dict)]
    kinds = [b.id["type"] for b in buttons]
    assert kinds.index("new-protocol") < kinds.index("new-source")
    (picker,) = [d for d in _find(page, "Dropdown") if d.id == "new-capture"]
    assert [o["value"] for o in picker.options] == [10]
    usecases = {b.id["req"]: b.className for b in buttons if b.id["type"] == "new-usecase"}
    assert all("hidden" in usecases[r["id"]] for r in WIZARD_REQUIREMENTS)
    assert all("hidden" not in usecases[r["id"]] for r in IPV6_REQUIREMENTS)
    generate = next(b for b in buttons if b.id == {"type": "new-source", "source": "generate"})
    assert generate.disabled is True
    # Switching protocol drops choices that belong to the other one.
    data = {"captures": captures, "requirements": reqs}
    dis = {**wz.new_state(9, "UC1.4", step="capture"), "protocol": "dis"}
    moved, _, _, _, _ = nc.update(FakeClient(), dis, data, {"type": "new-protocol", "protocol": "ipv6"}, 1, [])
    assert moved["protocol"] == "ipv6" and moved["capture_id"] is None and moved["requirement_id"] is None
    shown = nc.respond(FakeClient(), {"type": "new-protocol", "protocol": "ipv6"}, 1, dis, data, [], None)
    assert [o["value"] for o in shown[5]] == [10]
    # The protocol of a preselected capture wins, so Try it lands on IPv6.
    tried = nc.layout(_new_client(requirements=reqs, captures=captures), capture="10", step="usecase")
    (state,) = [s.data for s in _find(tried, "Store") if s.id == "new-state"]
    assert state["protocol"] == "ipv6"


def test_rules_filter_by_protocol_and_ipv6_rules_apply_to_packets():
    from janett_ai.ui.pages import rules, rules_views

    ip63 = {**IPV6_REQUIREMENTS[2], "covered_by_janett": False, "approved_rules": ["SEED6-SRC-NOT-MULTICAST"]}
    multicast = {
        "id": "SEED6-SRC-NOT-MULTICAST",
        "version": 1,
        "title": "Source address is not multicast",
        "cites": ["IP6.3"],
        "applies_to": None,
        "kind": "field",
        "protocol": "ipv6",
        "params": {"field": "src_is_multicast", "op": "eq", "value": 0},
        "status": "approved",
        "author": "seed",
        "critiques": [],
    }
    reqs, all_rules = [UC14, ip63], [SEED_LENGTH, multicast]
    ipv6 = text_of(rules_views.rules_view(reqs, all_rules, protocol="ipv6"))
    assert "Source address must not be multicast." in ipv6 and "all packets" in ipv6
    assert "SEED-LENGTH" not in ipv6
    dis = text_of(rules_views.rules_view(reqs, all_rules, protocol="dis"))
    assert "SEED-LENGTH" in dis and "SEED6" not in dis
    (choice,) = [
        d for d in _find(rules.layout(FakeClient(requirements=reqs, rules=[])), "Dropdown") if d.id == "rules-protocol"
    ]
    assert [o["value"] for o in choice.options] == [rules_views.ALL, "dis", "ipv6"]


def test_manual_and_ai_use_cases_follow_the_captures_protocol():
    from janett_ai.ui.pages import manual

    reqs = [UC14, *IPV6_REQUIREMENTS]
    protocols = {"1": "dis", "2": "ipv6"}
    assert [o["value"] for o in manual.use_case_options(reqs, protocols, 2)] == [r["id"] for r in IPV6_REQUIREMENTS]
    assert [o["value"] for o in manual.use_case_options(reqs, protocols, 1)] == ["UC1.4"]
    assert len(manual.use_case_options(reqs, protocols, None)) == len(reqs)
    # Before a use case is chosen, an IPv6 capture shows IPv6 columns.
    groups = manual.grid_columns(reqs, None, True, "ipv6")
    assert [g["headerName"] for g in groups][:2] == ["Capture", "IPv6 header"]
    fields = {c["field"]: c["headerName"] for g in groups for c in g["children"]}
    assert fields["hop_limit"] == "Hop limit" and "pdu_type" not in fields


def test_a_dis_query_wins_over_a_remembered_ipv6_choice():
    """Dash replays a remembered edit when the rendered value equals its original, so `?protocol=dis` must not persist."""
    from janett_ai.ui.pages import home

    client = _home_client(requirements=[*HOME_REQUIREMENTS, *IPV6_REQUIREMENTS])
    for query in ("dis", "ipv6"):
        (switch,) = [c for c in _find(home.layout(client, protocol=query), "RadioItems") if c.id == "home-protocol"]
        assert switch.value == query and not switch.persistence
    (switch,) = [c for c in _find(home.layout(client), "RadioItems") if c.id == "home-protocol"]
    assert switch.persistence is True and switch.persistence_type == "session"


def test_home_hint_and_notebook_card_say_it_is_scored_by_labels():
    from janett_ai.ui.pages import home

    page = home.layout(_home_client(requirements=[*HOME_REQUIREMENTS, *IPV6_REQUIREMENTS]), protocol="ipv6")
    text = text_of(page)
    assert home.HELLO_HINT in text and "Each one generates a small capture with one planted fault" not in text
    (notebook,) = [c for c in _find(page, "BentoCard") if getattr(c, "id", None) == "hello-notebook-example"]
    assert "labeled packets" in notebook.description
    assert home.NOTEBOOK_SCORING in text_of(notebook) and "labels" in home.NOTEBOOK_SCORING


def test_rules_use_cases_follow_the_protocol_filter():
    from janett_ai.ui.pages import rules, rules_views

    reqs = [UC14, *IPV6_REQUIREMENTS]
    options, value = rules.use_case_choices(reqs, "ipv6", "UC1.4")
    assert [o["value"] for o in options] == [rules_views.ALL, *(r["id"] for r in IPV6_REQUIREMENTS)]
    assert value == rules_views.ALL  # UC1.4 isn't an IPv6 use case, so the filter clears it
    options, value = rules.use_case_choices(reqs, "ipv6", "IP6.3")
    assert value == "IP6.3"
    options, value = rules.use_case_choices(reqs, "dis", "IP6.3")
    assert [o["value"] for o in options] == [rules_views.ALL, "UC1.4"] and value == rules_views.ALL
    assert len(rules.use_case_choices(reqs, rules_views.ALL, "UC1.4")[0]) == len(reqs) + 1
    app = ui.create_dash(FakeClient())
    (key,) = [k for k in app.callback_map if "rules-use-case.options" in k]
    assert "rules-use-case.value" in key
    assert [i["id"] for i in app.callback_map[key]["inputs"]] == ["rules-protocol"]


def test_home_labeled_recall_says_what_the_labels_cover():
    from janett_ai.ui.pages import home

    run = {"id": 12, "capture_id": 7, "requirement_id": "IP6.3", "model": "m", "status": "done"}
    score = [{"requirement": narrate.LABELS_REQUIREMENT, "recall": 0.2, "precision": 1.0}]
    recall, hint = home._recall(_home_client(agent_run={**run, "score": score}), run)
    assert recall == narrate.percent(0.2)
    assert hint.endswith(narrate.labels_scope("IP6.3"))


# Controller and observer lanes, run settings, and inconclusive counts

CITE = {
    "corpus": "rfc",
    "page": "3",
    "chunk_id": "c1",
    "quote": "invented quote",
    "start": 1,
    "end": 5,
    "status": "verified",
    "reason": "",
    "label": "RFC 8200 §3",
}


def _observation(**over):
    return {
        "round": 1,
        "packet": 7,
        "rule_id": "AI-x",
        "rule_version": 1,
        "outcome": "fail",
        "assessment": "dispute",
        "explanation": "The header is fine.",
        "citations": [CITE],
        "fields": [],
        "initial": {"assessment": "agree", "explanation": "First look."},
        "critique": {"stance": "challenge", "reason": "Quote the spec.", "citations": []},
        **over,
    }


def test_observer_lane_cards():
    run = _run(observations=[_observation(), _observation(packet=9, assessment="agree", initial=None, critique=None)])
    lane = ai_views.observer_lane(run, 1)
    text = text_of(lane)
    assert "Disputes" in text and "Agrees" in text
    assert "Rule says fail" in text
    assert "Policy check" in text and "Challenges" in text and "Quote the spec." in text
    assert "Revised answer" in text and "First look." in text
    assert "the model's words" in text.lower()
    # Packet chips open the inspector; citation chips use the page's citation panel.
    assert '"type": "ai-packet", "capture": 1, "index": 7' in text
    assert '"type": "ai-cite-chip"' in text
    ids = [c.id for c in _find(lane, "Button")]
    assert len({str(i) for i in ids}) == len(ids)


def test_observer_lane_is_empty_before_any_observation():
    assert ai_views.NO_OBSERVATIONS in text_of(ai_views.observer_lane(_run(), 1))
    assert "No observations yet" in text_of(ai_views.observer_lane(_run(status="running"), 1))


def test_controller_lane_rounds_and_decision_reason():
    steps = [
        {"step": 1, "kind": "model", "role": "controller", "round": 1, "content": {"tool_calls": []}},
        {"step": 2, "kind": "model", "role": "controller", "round": 2, "content": {"tool_calls": []}},
    ]
    decisions = [
        {"round": 1, "action": "revise_rule", "reason": "The rule is too broad.", "final": False},
        {"round": 2, "action": "accept", "reason": "Good enough.", "final": True},
    ]
    run = _run(steps=steps, decisions=decisions)
    lane = ai_views.controller_lane(run)
    headlines = [c["headline"] for c in lane]
    assert headlines.index("Round 1") < headlines.index("Decision: Revise the rule") < headlines.index("Round 2")
    assert headlines[-1] == "Decision: Accept"
    by_headline = {c["headline"]: c for c in lane}
    assert by_headline["Decision: Revise the rule"]["reasoning"] == "The rule is too broad."
    assert ai_views.run_state(run, [REQUIREMENT])["steps"][0]["key"].startswith("4:")


def test_finding_card_shows_disputed_count_and_inconclusive_reason():
    finding = {
        "requirement": "UC1.4",
        "rule_id": "AI-x",
        "rule_version": 1,
        "packets": [7, 8, 9],
        "note": "n",
        "status": "confirmed",
        "reason": "",
    }
    unchecked = {**CITE, "status": "unverified"}
    observations = [
        _observation(packet=7),
        _observation(packet=7, round=2),  # The same packet counts once.
        _observation(packet=8, citations=[unchecked]),  # Disputes without a verified citation.
        _observation(packet=9, assessment="agree"),
        _observation(packet=11),  # Not in the finding.
    ]
    text = text_of(ai_views.findings_view(_run(findings=[finding], observations=observations), 0))
    assert "Disputed on 1 packet" in text
    assert "Inconclusive" not in text
    unsure = {**finding, "status": "inconclusive", "reason": "Quote not found in RFC 8200 §3"}
    text = text_of(ai_views.findings_view(_run(findings=[unsure], observations=[]), 0))
    assert "Inconclusive" in text and json.dumps("Quote not found in RFC 8200 §3")[1:-1] in text
    assert "Disputed on" not in text


def test_score_tiles_show_inconclusive():
    score = [
        {
            "requirement": "UC1.4",
            "planted": 2,
            "detected": 1,
            "false_alarms": 0,
            "precision": 1.0,
            "recall": 0.5,
            "inconclusive": 3,
        }
    ]
    scores = ai_views.run_state(_run(score=score), [REQUIREMENT])["scores"]
    assert [t.value for t in _find(scores, "NumberTicker")] == [50, 100, 0, 3]
    text = text_of(scores)
    assert "Inconclusive" in text and "3 packets" in text


def test_run_page_draws_the_architecture():
    page = ai.layout(_page_client(agent_runs=[]))
    (canvas,) = _find(page, "ArchitectureCanvas")
    assert canvas.id == "ai-canvas"
    assert not _find(page, "WorkflowCanvas")
    assert "ai-observer" in text_of(page)


def test_run_form_has_settings_with_defaults():
    page = ai.layout(_page_client(agent_runs=[]))
    fields = {c.id: c for c in _find(page, "Input") if str(c.id).startswith("agent-")}
    budget = fields["agent-observer-budget"]
    assert (budget.type, budget.min, budget.max, budget.value) == ("number", 0, 50, 8)
    assert "jn-number" in budget.className
    assert "agent-rounds" not in fields  # rounds are automatic (D49)
    hints = {c.children for c in _find(page, "P")}
    assert "Packets the observer reviews, 0–50" in hints
    assert not any("revise" in str(h) for h in hints)
    (critic,) = [c for c in _find(page, "Dropdown") if c.id == "agent-critic"]
    assert critic.value == "auto"
    assert [o["label"] for o in critic.options][:2] == ["Automatic", "None"]
    assert critic.options[2] == {"label": "M", "value": "m"}


def test_run_form_shows_the_settings_of_the_run_it_opens():
    run = _run(observer_budget=5, rounds=3, critic_model=None, steps=[])
    page = ai.layout(_page_client(agent_run=run, agent_runs=[]), run_id="4")
    fields = {c.id: c for c in _find(page, "Input") if str(c.id).startswith("agent-")}
    assert fields["agent-observer-budget"].value == 5
    (critic,) = [c for c in _find(page, "Dropdown") if c.id == "agent-critic"]
    assert critic.value == "none"


def test_run_form_sends_settings():
    client = FakeClient(start_agent={"id": 9})
    assert agent_start(client, observer_budget=7, critic="none") == (9, None)
    assert client.calls == [("start_agent", (3, "UC1.4", "m", False), {"observer_budget": 7, "critic": "none"})]
    client = FakeClient(start_agent={"id": 9})
    agent_start(client, observer_budget=None, critic=None)
    assert client.calls[0][2] == {"observer_budget": 8, "critic": "auto"}
    agent_start(client, observer_budget=-4, critic="m")
    assert client.calls[1][2] == {"observer_budget": 0, "critic": "m"}
    app = ui.create_dash(_page_client(agent_runs=[]))
    (key,) = [k for k, v in app.callback_map.items() if getattr(v.get("callback"), "__name__", "") == "run_agent"]
    states = {i["id"] for i in app.callback_map[key]["state"]}
    assert {"agent-observer-budget", "agent-critic"} <= states
    assert "agent-rounds" not in states


def agent_start(client, **settings):
    from janett_ai.ui import agent as agent_module

    return agent_module.start(client, 3, "UC1.4", "m", False, **settings)


def test_home_recall_hover_mentions_inconclusive_only_above_zero():
    from janett_ai.ui.pages import home

    run = {"id": 4, "status": "done", "requirement_id": "UC1.4"}
    row = {"requirement": "UC1.4", "planted": 2, "detected": 1, "false_alarms": 0, "recall": 0.5, "precision": 1.0}
    _, plain = home._recall(_home_client(agent_run={**run, "score": [{**row, "inconclusive": 0}]}), run)
    _, hover = home._recall(_home_client(agent_run={**run, "score": [{**row, "inconclusive": 2}]}), run)
    assert "nconclusive" not in plain
    assert "2 packets" in hover and "inconclusive" in hover


def test_disputed_count_ignores_observations_of_another_rule_version():
    finding = {"requirement": "UC1.4", "rule_id": "AI-x", "rule_version": 2, "packets": [7], "note": "n"}
    old = _observation(packet=7, rule_version=1)
    assert ai_views.disputed_packets(finding, [old]) == 0
    assert ai_views.disputed_packets(finding, [old, _observation(packet=7, rule_version=2)]) == 1
    assert "Disputed on" not in text_of(ai_views.findings_view(_run(findings=[finding], observations=[old]), 0))


# RAG Knowledge

KNOWLEDGE_ROWS = [
    {
        "requirement_id": "R-1",
        "revision": 1,
        "level": "shall",
        "status": "approved",
        "context": None,
        "text": "An invented unit keeps one tag.",
        "pdu_types": [1, 2],
        "fields": ["tag", "size"],
        "not_checkable": False,
    },
    {
        "requirement_id": "R-2",
        "revision": 1,
        "level": "may",
        "status": "draft",
        "context": None,
        "text": "An invented unit may carry a note.",
        "pdu_types": [],
        "fields": [],
        "not_checkable": False,
    },
]


def _knowledge_client(**over):
    base = {"standard_requirements": {"total": 2, "ranked": False, "rows": KNOWLEDGE_ROWS}}
    return FakeClient(**{**base, **over})


def test_knowledge_layout_has_both_tabs():
    from janett_ai.ui.pages import knowledge

    page = knowledge.layout(_knowledge_client())
    text = text_of(page)
    assert "RAG Knowledge" in text and "Standard passages" in text and "Standard requirements" in text
    assert [link.href for link in _find(page, "Link")] == ["/knowledge?tab=passages", "/knowledge?tab=requirements"]
    assert [d.id for d in _find(page, "Dropdown")] == ["knowledge-corpus", "knowledge-level", "knowledge-status"]
    assert knowledge.active_tab("nonsense") == "passages"


def test_knowledge_requirements_tab_fills_the_grid_from_the_client():
    from janett_ai.ui.pages import knowledge

    client = _knowledge_client()
    page = knowledge.layout(client, tab="requirements")
    assert client.calls == [("standard_requirements", (), {"limit": 50})]
    (grid,) = _find(page, "AgGrid")
    assert [c["headerName"] for c in grid.columnDefs] == [
        "ID",
        "Revision",
        "Level",
        "Status",
        "PDU types",
        "Fields",
        "Text",
    ]
    assert grid.rowData[0]["requirement_id"] == "R-1" and grid.rowData[0]["pdu_types"] == "1, 2"
    assert grid.rowData[0]["text"] == "An invented unit keeps one tag."
    dropdowns = {d.id: d for d in _find(page, "Dropdown")}
    assert dropdowns["knowledge-level"].options == ["shall", "should", "may"]
    assert dropdowns["knowledge-status"].options == ["approved", "draft"]
    (label,) = [x for x in _find(page, "Span") if getattr(x, "id", None) == "knowledge-range"]
    assert label.children == "Showing 1\u20132 of 2"


def test_knowledge_requirements_tab_explains_an_empty_store():
    from janett_ai.ui.pages import knowledge, knowledge_views

    page = knowledge.layout(
        _knowledge_client(standard_requirements={"total": 0, "ranked": False, "rows": []}), tab="requirements"
    )
    assert knowledge_views.NO_STANDARD_REQUIREMENTS in text_of(page)
    assert "No standard requirements yet. Run `scripts/import-standard-requirements.sh` on the host" in text_of(page)
    (empty,) = [d for d in _find(page, "Div") if getattr(d, "id", None) == "knowledge-empty"]
    assert "No standard requirements yet." in text_of(empty)


def test_knowledge_ranked_range_says_best_matches():
    from janett_ai.ui.pages import knowledge_views as kv

    assert kv.range_label(0, 50, 140, True) == "Showing 1\u201350 of the best matches"
    assert kv.range_label(50, 50, 200, False) == "Showing 51\u2013100 of 200"
    assert kv.range_label(0, 0, 0, True) == kv.NO_MATCHES
    assert kv.page_buttons(0, 50, 140) == (True, False)
    assert kv.page_buttons(100, 40, 140) == (False, True)


def test_knowledge_search_passes_filters_and_pages():
    from janett_ai.ui.pages import knowledge

    client = _knowledge_client()
    found, alert = knowledge.search_requirements(client, " tag ", "shall", None, 50)
    assert alert is None and found["total"] == 2
    assert client.calls == [
        ("standard_requirements", (), {"q": "tag", "level": "shall", "status": None, "limit": 50, "offset": 50})
    ]
    _, alert = knowledge.search_requirements(
        _knowledge_client(standard_requirements=ApiError(0, "could not reach the API")), "", None, None, 0
    )
    assert "could not reach the API" in text_of(alert)


def test_knowledge_passage_cards():
    from janett_ai.ui.pages import knowledge_views as kv

    cards = kv.passage_cards([{"chunk_id": 1, "page": 12, "text": "An invented passage."}], "tag")
    assert "Page 12" in text_of(cards) and "An invented passage." in text_of(cards)
    assert kv.ENTER_QUERY in text_of(kv.passage_cards([], " "))
    assert kv.NO_PASSAGES in text_of(kv.passage_cards([], "tag"))


RELATED = [
    {"requirement_id": f"R-{i}", "revision": 1, "level": "shall", "text": f"Invented sentence {i}."}
    for i in range(1, 6)
]


def test_new_check_cards_render_five_related_ids_with_hover_text():
    page = nc.layout(_new_client(), step="usecase")
    placeholders = [
        s.id["req"]
        for s in _find(page, "Span")
        if isinstance(getattr(s, "id", None), dict) and s.id["type"] == "new-related"
    ]
    assert placeholders == ["UC1.1", "UC1.4", "UC2.3"]
    client = _new_client(related_requirements=RELATED)
    strips = nc.related_for(client, ["UC1.1"])
    text = text_of(html.Div(strips[0]))
    assert "Related standard requirements" in text
    for i in range(1, 6):
        assert f"R-{i}" in text and f"Invented sentence {i}." in text
    assert text.count("shall") == 5
    assert client.calls == [("related_requirements", ("UC1.1", 5))]


def test_new_check_ipv6_cards_have_no_related_section():
    ipv6 = {
        "id": "IP6.2",
        "title": "Hop limit",
        "text": "Invented text.",
        "protocol": "ipv6",
        "hello_world": "x",
        "drafting": "now",
    }
    page = nc.layout(_new_client(requirements=[*WIZARD_REQUIREMENTS, ipv6]), step="usecase")
    cards = [b.id["req"] for b in _find(page, "Button") if isinstance(b.id, dict) and b.id.get("type") == "new-usecase"]
    placeholders = [
        s.id["req"]
        for s in _find(page, "Span")
        if isinstance(getattr(s, "id", None), dict) and s.id["type"] == "new-related"
    ]
    assert "IP6.2" in cards and placeholders == ["UC1.1", "UC1.4", "UC2.3"]


def test_new_check_related_failure_leaves_only_that_card_empty():
    def handler(request):
        if "UC1.4" in request.url.path:
            return httpx.Response(500, json={"detail": "boom"})
        return httpx.Response(200, json=RELATED[:1])

    client = ApiClient("http://api", "k", transport=httpx.MockTransport(handler))
    strips = nc.related_for(client, ["UC1.1", "UC1.4"])
    assert strips[1] == [] and "R-1" in text_of(html.Div(strips[0]))


def test_knowledge_a_new_search_or_filter_resets_paging():
    from janett_ai.ui.pages.knowledge import PAGE_SIZE, next_offset

    for trigger in ("knowledge-q", "knowledge-level", "knowledge-status"):
        assert next_offset(trigger, True, 2 * PAGE_SIZE) == 0
    assert next_offset("knowledge-next", True, PAGE_SIZE) == 2 * PAGE_SIZE
    assert next_offset("knowledge-prev", True, PAGE_SIZE) == 0
    assert next_offset("knowledge-prev", True, 0) == 0
    assert next_offset("knowledge-next", False, 0) is None


def test_knowledge_status_dropdown_offers_every_status_whatever_the_first_page_holds():
    from janett_ai.ui.pages import knowledge

    one = {"total": 1, "ranked": False, "rows": KNOWLEDGE_ROWS[:1]}
    page = knowledge.layout(_knowledge_client(standard_requirements=one), tab="requirements")
    (status,) = [d for d in _find(page, "Dropdown") if d.id == "knowledge-status"]
    assert status.options == ["approved", "draft"]


def test_running_canvas_note_says_the_round_and_the_dispute():
    steps = [
        _component_step(1, "model", "planning", {"tool_calls": []}),
        {
            "step": 2,
            "kind": "round",
            "role": "controller",
            "round": 2,
            "component": "planning",
            "content": {"action": "revise_rule", "disputes": [{"packet": 7}]},
        },
    ]
    note = text_of(ai_views.run_state(_run(status="running", steps=steps), [REQUIREMENT])["canvas_note"])
    assert "Round 2 of up to 3: BAU disputed packet 7." in note and "The run is in Planning." in note


def test_selecting_a_component_shows_its_details_card():
    page = ai.layout(_page_client(agent_runs=[]))
    (hint,) = [d for d in _find(page, "Div") if getattr(d, "id", None) == "ai-component"]
    assert ai_views.PICK_COMPONENT in text_of(hint)
    app = ui.create_dash(_page_client(agent_runs=[]))
    (key,) = [k for k, v in app.callback_map.items() if getattr(v.get("callback"), "__name__", "") == "show_component"]
    assert key == "ai-component.children"
    show = app.callback_map[key]["callback"].__wrapped__
    card = text_of(show("rag"))
    detail = narrate.COMPONENT_DETAILS["rag"]
    assert "RAG Knowledge" in card and "Code decides" in card and detail["what"] in card and detail["outputs"] in card
    # Clearing the selection takes the card away and brings back the hint.
    cleared = text_of(show(None))
    assert ai_views.PICK_COMPONENT in cleared and detail["what"] not in cleared


def test_thinking_starts_off_even_after_a_run_that_used_it():
    client = FakeClient(
        captures=[], requirements=[REQUIREMENT], models=[{"id": "m", "label": "M", "default": True}], agent_runs=[]
    )
    options, _ = ai._options(client)
    run = {"id": 9, "capture_id": 1, "requirement_id": "UC1.4", "model": "m", "think": True, "observer_budget": 8}
    controls = ai._controls(options, run, [], running=False)
    (think,) = [c for c in _find(controls, "Checklist") if c.id == "agent-think"]
    assert think.value == []
    assert ai.THINK_HINT == "Slower; can stall small models."
    assert ai.THINK_HINT in text_of(controls)


def test_the_observer_lane_comes_first_with_the_brief_then_the_reviews(make):  # noqa: F811
    client = make(chat=FakeChatProvider([expect(), *happy_turns()]))
    capture_id = _generate(client, faults=["bad_length"])["id"]
    run = _wait_agent(client, _start_agent(client, capture_id, observer_budget=0).json()["id"])
    body = ai_views.run_view(ai_views.run_state(run, client.get("/requirements").json()))
    text = text_of(body)
    assert text.index('"Observer"') < text.index('"Controller"')
    (brief,) = [t for t in _find(body, "StepTimeline") if getattr(t, "className", None) == "observer-brief"]
    headlines = [c["headline"] for c in brief.steps]
    assert headlines[-1] == "BAU stated what it expects to see"
    assert all(c["key"].startswith(f"{run['id']}:brief:") for c in brief.steps)
    lane = text_of(ai_views.observer_lane(run, capture_id))
    for words in ("Round 1", ai_views.BRIEF_HEADING, ai_views.REVIEW_HEADING, ai_views.NO_ROUND_OBSERVATIONS):
        assert words in lane
    assert ai_views.OBSERVER_DESCRIPTION.startswith("Monitoring, RAG Knowledge, and BAU.")
    assert ai_views.CONTROLLER_DESCRIPTION.startswith("Planning, Policies, and Execution.")


def test_a_run_recorded_before_the_split_moves_its_brief_too():
    steps = [
        _component_step(1, "evidence", "rag", {"items": []}),
        _component_step(2, "expectation", "bau", {"text": "x", "clauses": []}),
        _component_step(3, "model", "planning", {"tool_calls": []}),
        {**_component_step(4, "evidence", "rag", {"items": []}), "round": 2},
        {**_component_step(5, "model", "planning", {"tool_calls": []}), "round": 2},
        {
            **_component_step(6, "tool", "monitoring", {"name": "query_packets", "arguments": {}, "result": {}}),
            "round": 2,
        },
    ]
    run = _run(steps=steps)
    assert {n: [c["key"] for c in cards] for n, cards in narrate.narrate_brief(run).items()} == {
        1: ["1", "2"],
        2: ["4"],
    }
    keys = [s["key"] for s in ai_views.run_state(run, [REQUIREMENT])["steps"]]
    assert keys == ["4:round-1", "4:3", "4:round-2", "4:5", "4:6"]
