import base64
import json

import httpx

from janett_ai.ui import app as ui
from janett_ai.ui import compare
from janett_ai.ui.client import ApiClient, ApiError
from janett_ai.ui.pages import rules as rules_page
from janett_ai.ui.pages import rules_views


class FakeClient:
    def __init__(self, **overrides):
        self.calls = []
        self.overrides = overrides

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.calls.append((name, args, kwargs) if kwargs else (name, args))
            if name in self.overrides:
                result = self.overrides[name]
                if isinstance(result, Exception):
                    raise result
                return result
            raise AssertionError(f"unexpected call {name}")

        return call


def text_of(component) -> str:
    return json.dumps(component.to_plotly_json(), default=lambda o: o.to_plotly_json())


def test_run_callback():
    client = FakeClient(run={"id": 7, "capture_id": 3, "verdicts": []})
    run_id, alert = ui.run_capture(client, 3)
    assert client.calls == [("run", (3,))]
    assert run_id == 7
    assert alert is None


def test_error_alert():
    client = FakeClient(run=ApiError(409, "no manifest loaded"))
    run_id, alert = ui.run_capture(client, 3)
    assert run_id is None
    assert "no manifest loaded" in text_of(alert)


def test_generate_passes_faults():
    client = FakeClient(generate={"id": 2})
    cid, alert = ui.generate_capture(client, ["bad_length"])
    assert cid == 2 and alert is None
    assert client.calls == [("generate", (["bad_length"],))]


def test_upload_decodes_contents():
    client = FakeClient(upload={"id": 1})
    data = base64.b64encode(b"pcapbytes").decode()
    ui.upload_capture(client, f"data:application/octet-stream;base64,{data}", "x.pcap")
    assert client.calls == [("upload", ("x.pcap", b"pcapbytes"))]


def test_results_table_flags_failures():
    run = {
        "id": 1,
        "capture_id": 3,
        "created": "2026-11-16",
        "verdicts": [
            {
                "rule_id": "r1",
                "rule_version": 1,
                "outcome": "fail",
                "checked": 5,
                "failed": 2,
                "packets": [1],
                "detail": "bad",
                "explanation": None,
            }
        ],
        "score": [{"requirement": "UC1.1", "planted": 1, "detected": 1, "false_alarms": 0}],
    }
    rules = [{"id": "r1", "version": 1, "cites": ["UC1.1"]}]
    s = text_of(ui.results_view(FakeClient(get_run=run, rules=rules), 1))
    assert "UC1.1" in s and "False alarms" in s
    assert "style_data_conditional" in s and "{outcome} = fail" in s


def test_rules_view_statuses():
    reqs = [
        {
            "id": "UC1.1",
            "group": "UC1",
            "title": "t",
            "text": "x",
            "drafting": "now",
            "covered_by_janett": True,
            "approved_rules": [],
            "fields": [],
        },
        {
            "id": "UC1.5",
            "group": "UC1",
            "title": "t",
            "text": "x",
            "drafting": "now",
            "covered_by_janett": False,
            "approved_rules": [],
        },
        {
            "id": "UC2.1",
            "group": "UC2",
            "title": "t",
            "text": "x",
            "drafting": "now",
            "covered_by_janett": False,
            "approved_rules": ["a"],
        },
    ]
    rules = [
        {
            "id": "s",
            "version": 1,
            "status": "approved",
            "author": "seed",
            "title": "seed",
            "cites": ["UC1.1"],
            "applies_to": None,
            "kind": "field",
            "params": {"field": "protocol_version", "op": "eq", "value": 7},
            "critiques": [],
        },
        {
            "id": "d",
            "version": 1,
            "status": "draft",
            "author": "llm",
            "title": "drafted",
            "cites": ["UC1.5"],
            "applies_to": [1],
            "kind": "field",
            "params": {"field": "status_lvc", "op": "in", "value": [0, 1]},
            "critiques": [{"verdict": "ok", "remarks": "looks fine"}],
        },
    ]
    s = text_of(rules_views.rules_view(reqs, rules))
    for label in ("Covered by JANETT", "Approved", "Mark reviewed", "looks fine"):
        assert label in s
    assert '"action": "approve"' not in s  # the only drafted rule is a draft
    assert "Draft with AI" in s  # UC1.5 has no approved rule


def test_create_dash_builds_layout():
    app = ui.create_dash(
        ApiClient("http://api", "k", transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[])))
    )
    assert app.layout is not None
    assert "Janett AI" in text_of(app.layout())


def test_score_panel_renders_from_get_run():
    run = {
        "id": 1,
        "capture_id": 3,
        "created": "x",
        "verdicts": [],
        "score": [{"requirement": "UC1.4", "planted": 2, "detected": 2, "false_alarms": 0}],
    }
    s = text_of(ui.results_view(FakeClient(get_run=run, rules=[]), 1))
    assert "score-table" in s and "UC1.4" in s


def test_no_score_panel_without_score():
    run = {"id": 1, "capture_id": 3, "created": "x", "verdicts": []}
    assert "score-table" not in text_of(ui.results_view(FakeClient(get_run=run, rules=[]), 1))


def test_render_errors_go_to_the_shared_alert():
    boom = ApiError(0, "could not reach the API")
    client = FakeClient(captures=boom, requirements=boom, rules=boom, get_run=boom)
    for body, alert in (
        ui.render_captures(client),
        rules_page.render(client),
        ui.render_results(client, 1),
    ):
        assert "alert-dismiss" not in text_of(body)
        assert "could not reach the API" in text_of(alert)


def test_render_ok_clears_alert_without_dismiss_conflict():
    client = FakeClient(captures=[])
    _body, alert = ui.render_captures(client)
    assert alert is ui.no_update


def test_run_picker_lists_runs():
    client = FakeClient(runs=[{"id": 2, "capture_id": 1, "created": "t"}, {"id": 1, "capture_id": 1, "created": "t"}])
    options, alert = ui.run_options(client)
    assert [o["value"] for o in options] == [2, 1] and alert is ui.no_update


def _card_actions(rule: dict) -> set[str]:
    base = {"title": "t", "cites": [], "critiques": [], "kind": "cross_field", "applies_to": None}
    card = text_of(rules_views.rule_card({**base, "params": {"left": "length", "right": "datagram_length"}, **rule}))
    return {a for a in ("review", "approve", "retire") if f'"action": "{a}"' in card}


def test_rule_card_buttons_follow_status():
    base = {"id": "r", "version": 1, "author": "llm"}
    assert _card_actions({**base, "status": "draft"}) == {"review"}
    assert _card_actions({**base, "status": "reviewed"}) == {"approve"}
    assert _card_actions({**base, "status": "approved"}) == {"retire"}
    assert _card_actions({**base, "status": "retired"}) == set()


def test_retire_action_calls_api():
    client = FakeClient(retire={"status": "retired"})
    assert rules_page.rule_action(client, "retire", "r", 3) is None
    assert client.calls == [("retire", ("r", 3))]


def test_results_table_highlights_errors():
    run = {"id": 1, "capture_id": 3, "created": "x", "verdicts": []}
    s = text_of(ui.results_view(FakeClient(get_run=run, rules=[]), 1))
    assert "{outcome} = error" in s


def test_client_retire_posts():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path))
        return httpx.Response(200, json={"status": "retired"})

    ApiClient("http://api", "k", transport=httpx.MockTransport(handler)).retire("AI-x", 2)
    assert seen == [("POST", "/rules/AI-x/2/retire")]


def test_run_and_select_returns_options_holding_the_value():
    """Dash 4.5's Dropdown clears a value that isn't in its options, so both come back together."""
    client = FakeClient(
        run={"id": 7, "capture_id": 3, "verdicts": []},
        runs=[{"id": 7, "capture_id": 3, "created": "t"}, {"id": 6, "capture_id": 3, "created": "t"}],
    )
    options, value, alert = ui.run_and_select(client, 3)
    assert value == 7
    assert value in [o["value"] for o in options]
    assert alert is None


def test_run_and_select_error_leaves_picker_alone():
    client = FakeClient(run=ApiError(500, "boom"))
    options, value, alert = ui.run_and_select(client, 3)
    assert options is ui.no_update and value is ui.no_update
    assert "boom" in text_of(alert)


def test_callback_that_sets_run_select_value_also_sets_its_options():
    app = ui.create_dash(
        ApiClient("http://api", "k", transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[])))
    )
    setters = [key for key in app.callback_map if "run-select.value" in key]
    assert setters
    for key in setters:
        assert "run-select.options" in key, key


def _walk_ids(node, found: list, key: str):
    node = node.to_plotly_json() if hasattr(node, "to_plotly_json") else node
    if isinstance(node, dict):
        props = node.get("props", {})
        if key == "ids" and "id" in props:
            found.append(props["id"])
        _walk_ids(props.get("children"), found, key)
    elif isinstance(node, list):
        for n in node:
            _walk_ids(n, found, key)
    return found


def test_compare_panel_holds_the_run_controls():
    ids = _walk_ids(compare.layout(), [], "ids")
    for ident in ("compare-run", "run-select", "results-body", "export-json", "export-csv"):
        assert ident in ids
    assert "Approved rules run" in text_of(compare.layout())


def test_run_button_moved_off_the_captures_table():
    client = FakeClient(captures=[{"id": 1, "name": "n", "created": "t", "size": 1, "has_planted": False}])
    assert '"type": "run"' not in text_of(ui.captures_view(client))


def _layout_ids(component, found: set) -> set:
    ident = getattr(component, "id", None)
    if isinstance(ident, str):
        found.add(ident)
    children = getattr(component, "children", None)
    for child in children if isinstance(children, list | tuple) else [children]:
        if hasattr(child, "to_plotly_json"):
            _layout_ids(child, found)
    return found


# Components that callbacks render at run time, so they are not in any page's initial layout.
_DYNAMIC_IDS = {"alert-dismiss", "explain-btn", "explain-panel", "results-table"}


def test_every_callback_id_exists_in_some_page_layout():
    import dash

    client = FakeClient(captures=[], requirements=[], models=[], agent_runs=[], rules=[], skills=[])
    app = ui.create_dash(client)
    ids = _layout_ids(app.layout() if callable(app.layout) else app.layout, set(_DYNAMIC_IDS))
    for page in dash.page_registry.values():
        layout = page["layout"]
        _layout_ids(layout() if callable(layout) else layout, ids)
    missing = set()
    for key, spec in app.callback_map.items():
        refs = [r.rsplit(".", 1)[0] for r in key.strip(".").split("...")]
        refs += [i["id"] for i in [*spec["inputs"], *spec["state"]] if isinstance(i["id"], str)]
        missing |= {r for r in refs if not r.startswith("{") and r not in ids}
    assert not missing


def _page_ids(app) -> tuple[set, list[set]]:
    import dash

    shell_ids = _layout_ids(app.layout() if callable(app.layout) else app.layout, set())
    pages = []
    for page in dash.page_registry.values():
        layout = page["layout"]
        pages.append(_layout_ids(layout() if callable(layout) else layout, set(_DYNAMIC_IDS)))
    return shell_ids, pages


def test_each_callback_reads_from_one_page():
    """A callback whose inputs span two pages, or a page and the shell, would fire where an input is missing."""
    app = ui.create_dash(FakeClient(captures=[], requirements=[], models=[], agent_runs=[], rules=[], skills=[]))
    shell_ids, pages = _page_ids(app)
    for key, spec in app.callback_map.items():
        ids = [i["id"] for i in [*spec["inputs"], *spec["state"]]]
        refs = {i for i in ids if isinstance(i, str) and not i.startswith("{")} - shell_ids
        assert not refs or any(refs <= page for page in pages), (key, refs)
        # A shell input would fire it on every page, where its page inputs are missing.
        shell_inputs = {i["id"] for i in spec["inputs"] if i["id"] in shell_ids}
        assert not (refs and shell_inputs), (key, shell_inputs)


def test_rules_page_renders_when_it_opens_and_filters_rerender():
    client = FakeClient(requirements=[], rules=[])
    assert "rules-body" in text_of(rules_page.layout(client))
    assert [c[0] for c in client.calls] == ["requirements", "rules"]
    app = ui.create_dash(FakeClient())
    (key,) = [k for k in app.callback_map if "rules-body.children" in k]
    inputs = [i["id"] for i in app.callback_map[key]["inputs"]]
    assert inputs == ["rules-refresh", "rules-use-case", "rules-status", "rules-search"]


def test_no_output_is_claimed_by_two_callbacks():
    """Dash rejects two callbacks whose duplicate outputs share a key; the key hashes the inputs."""
    from collections import Counter

    app = ui.create_dash(FakeClient())
    outputs = Counter(o for key in app.callback_map for o in key.strip(".").split("..."))
    assert [o for o, n in outputs.items() if n > 1] == []


def test_explanation_panel_always_holds_the_explain_button():
    """The explanation callback reads `explain-btn`, so every panel has it; it shows only when it can help."""
    for args, shown in (((None, None, False), False), (("r", "why", True), False), (("r", None, True), True)):
        (button,) = [
            c for c in _walk_components(ui._explanation_panel(*args)) if getattr(c, "id", None) == "explain-btn"
        ]
        assert button.hidden is (not shown), args


def _walk_components(node):
    yield node
    children = getattr(node, "children", None)
    for child in children if isinstance(children, list | tuple) else [children]:
        if hasattr(child, "to_plotly_json"):
            yield from _walk_components(child)
