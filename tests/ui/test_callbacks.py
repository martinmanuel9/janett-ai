import base64
import json

import httpx

from janett_ai.ui import app as ui
from janett_ai.ui.client import ApiClient, ApiError
from janett_ai.ui.pages import captures, compare, rules_views
from janett_ai.ui.pages import rules as rules_page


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
    run_id, alert = compare.run_capture(client, 3)
    assert client.calls == [("run", (3,))]
    assert run_id == 7
    assert alert is None


def test_error_alert():
    client = FakeClient(run=ApiError(409, "no manifest loaded"))
    run_id, alert = compare.run_capture(client, 3)
    assert run_id is None
    assert "no manifest loaded" in text_of(alert)


def test_generate_passes_faults():
    client = FakeClient(generate={"id": 2})
    cid, alert = captures.generate_capture(client, ["bad_length"])
    assert cid == 2 and alert is None
    assert client.calls == [("generate", (["bad_length"],))]


def test_upload_decodes_contents():
    client = FakeClient(upload={"id": 1})
    data = base64.b64encode(b"pcapbytes").decode()
    captures.upload_capture(client, f"data:application/octet-stream;base64,{data}", "x.pcap")
    assert client.calls == [("upload", ("x.pcap", b"pcapbytes", "dis"))]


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


def test_render_errors_go_to_the_shared_alert():
    boom = ApiError(0, "could not reach the API")
    client = FakeClient(captures=boom, requirements=boom, rules=boom, get_run=boom)
    for body, alert in (
        captures.render_captures(client),
        rules_page.render(client),
    ):
        assert "alert-dismiss" not in text_of(body)
        assert "could not reach the API" in text_of(alert)


def test_render_ok_clears_alert_without_dismiss_conflict():
    client = FakeClient(captures=[])
    _body, alert = captures.render_captures(client)
    assert alert is ui.no_update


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


def test_client_retire_posts():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path))
        return httpx.Response(200, json={"status": "retired"})

    ApiClient("http://api", "k", transport=httpx.MockTransport(handler)).retire("AI-x", 2)
    assert seen == [("POST", "/rules/AI-x/2/retire")]


def test_callback_that_sets_run_select_value_also_sets_its_options():
    app = ui.create_dash(
        ApiClient("http://api", "k", transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[])))
    )
    setters = [key for key in app.callback_map if "run-select.value" in key]
    assert setters
    for key in setters:
        assert "run-select.options" in key, key


def test_run_button_moved_off_the_captures_table():
    client = FakeClient(captures=[{"id": 1, "name": "n", "created": "t", "size": 1, "has_planted": False}])
    assert '"type": "run"' not in text_of(captures.captures_view(client))


def _layout_ids(component, found: set) -> set:
    ident = getattr(component, "id", None)
    if isinstance(ident, str):
        found.add(ident)
    # Components can sit in props other than `children`, such as a `Dialog`'s `footer`.
    for prop in ["children", *getattr(component, "_children_props", [])]:
        nodes = getattr(component, prop, None)
        for child in nodes if isinstance(nodes, list | tuple) else [nodes]:
            if hasattr(child, "to_plotly_json"):
                _layout_ids(child, found)
    return found


def _page_layouts(page: dict) -> list:
    """Returns a page's layouts, one for each tab of the Policies page, so each tab's IDs count."""
    layout = page["layout"]
    if not callable(layout):
        return [layout]
    tabs = ({}, {"tab": "rules"}) if page["path"] == "/policies" else ({},)
    return [layout(**query) for query in tabs]


# Components that callbacks render at run time, so they are not in any page's initial layout.
_DYNAMIC_IDS = {"alert-dismiss"}


def test_every_callback_id_exists_in_some_page_layout():
    import dash

    client = FakeClient(
        captures=[],
        requirements=[],
        models=[],
        agent_runs=[],
        rules=[],
        skills=[],
        standard_requirements={"total": 0, "ranked": False, "rows": []},
    )
    app = ui.create_dash(client)
    ids = _layout_ids(app.layout() if callable(app.layout) else app.layout, set(_DYNAMIC_IDS))
    for page in dash.page_registry.values():
        for layout in _page_layouts(page):
            _layout_ids(layout, ids)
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
        for layout in _page_layouts(page):
            pages.append(_layout_ids(layout, set(_DYNAMIC_IDS)))
    return shell_ids, pages


def test_each_callback_reads_from_one_page():
    """A callback whose inputs span two pages, or a page and the shell, would fire where an input is missing."""
    app = ui.create_dash(
        FakeClient(
            captures=[],
            requirements=[],
            models=[],
            agent_runs=[],
            rules=[],
            skills=[],
            standard_requirements={"total": 0, "ranked": False, "rows": []},
        )
    )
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
    assert inputs == ["rules-refresh", "rules-protocol", "rules-use-case", "rules-status", "rules-search"]


def test_no_output_is_claimed_by_two_callbacks():
    """Dash rejects two callbacks whose duplicate outputs share a key; the key hashes the inputs."""
    from collections import Counter

    app = ui.create_dash(FakeClient())
    outputs = Counter(o for key in app.callback_map for o in key.strip(".").split("..."))
    assert [o for o, n in outputs.items() if n > 1] == []


def test_error_alert_is_themed_and_dismiss_is_a_button():
    """Inline light colors made the alert unreadable in the dark theme (contrast about 1.1:1)."""
    from janett_ai.ui.common import BUTTON, error_alert

    alert = error_alert("boom")
    assert not getattr(alert, "style", None)
    for cls in ("bg-red-500/10", "text-red-700", "dark:text-red-300", "border-red-500/40"):
        assert cls in alert.className.split()
    dismiss = alert.children[-1]
    assert dismiss.id == "alert-dismiss"
    assert dismiss.className == BUTTON


def test_navigation_clears_the_shared_alert():
    """The shared alert sits outside the page container, so a page change must clear it."""
    app = ui.create_dash(FakeClient())
    clears = [
        spec
        for key, spec in app.callback_map.items()
        if key.startswith("alert.children") and [i["id"] for i in spec["inputs"]] == ["url"]
    ]
    assert len(clears) == 1
    assert clears[0]["inputs"][0]["property"] == "pathname"


def test_rules_first_layout_applies_the_default_status_filter():
    from janett_ai.ui.pages import rules as rules_page

    reqs = [{"id": "UC1.4", "title": "Length", "protocol": "dis", "approved_rules": []}]
    live = {"id": "R-LIVE", "version": 1, "title": "Live", "cites": ["UC1.4"], "kind": "cross_field",
            "params": {"left": "length", "right": "datagram_length"}, "status": "draft", "author": "agent"}  # fmt: skip
    gone = {**live, "id": "R-GONE", "status": "retired"}
    client = FakeClient(requirements=reqs, rules=[live, gone])
    first = text_of(rules_page.layout(client))
    rerendered, _ = rules_page.render(client, "all", "current", "", "all")
    assert "1 rule shown" in first and "R-GONE" not in first
    assert text_of(rerendered) in first
