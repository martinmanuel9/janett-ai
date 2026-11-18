"""Tests for citation chips and the citation panel: highlighting, chip text, and the panel's three pages."""

import json

import dash
import httpx
import pytest

from janett_ai.ui import app as ui
from janett_ai.ui import citations
from janett_ai.ui.client import ApiClient, ApiError
from janett_ai.ui.pages import ai_views, compare, compare_views, rules_views
from tests.ui.test_callbacks import FakeClient, _layout_ids, text_of
from tests.ui.test_inspector import _find

TEXT = "Invented preamble. The hop limit decrements by one at each node. Invented closing."
QUOTE = "The hop limit decrements by one at each node."
START = TEXT.index(QUOTE)
END = START + len(QUOTE)

VERIFIED = {
    "corpus": "ipv6",
    "page": "8200 §3",
    "chunk_id": "c1",
    "quote": QUOTE,
    "start": START,
    "end": END,
    "status": "verified",
    "reason": "",
    "label": "RFC 8200 §3",
}
UNVERIFIED = {
    "corpus": "dis",
    "page": 42,
    "chunk_id": None,
    "quote": "invented quote",
    "start": None,
    "end": None,
    "status": "unverified",
    "reason": "Quote needs the DIS spec",
    "label": "DIS p. 42",
}
INVALID = {**UNVERIFIED, "status": "invalid", "reason": "Quote not found in DIS p. 42"}
PAGE = {"corpus": "ipv6", "page": "8200 §3", "label": "RFC 8200 §3", "text": TEXT}


def _chips(component):
    return _find(component, lambda c: isinstance(getattr(c, "id", None), dict))


def test_highlight_marks_exact_offsets():
    before, mark, after = citations.highlighted(TEXT, START, END)
    assert before == TEXT[:START] and after == TEXT[END:]
    assert type(mark).__name__ == "Mark" and mark.children == QUOTE


@pytest.mark.parametrize("span", [(None, None), (-1, -1), (5, 5), (9, 3), (0, 10_000)])
def test_highlight_leaves_text_alone_without_a_usable_span(span):
    assert citations.highlighted(TEXT, *span) == [TEXT]


def test_unverified_chip_text():
    (chip,) = _chips(citations.citation_chips("rules-cite", [UNVERIFIED]))
    assert "DIS p. 42" in text_of(chip) and "Quote needs the DIS spec" in text_of(chip)


def test_verified_chip_shows_a_check_and_invalid_chip_keeps_its_reason_in_the_title():
    verified, invalid = _chips(citations.citation_chips("rules-cite", [VERIFIED, INVALID]))
    assert "Verified" in text_of(verified) and "Quote needs" not in text_of(verified)
    assert invalid.title == "Quote not found in DIS p. 42"
    assert "amber" in invalid.className


def test_chip_id_carries_what_the_panel_needs():
    chips = _chips(citations.citation_chips("ai-cite", [VERIFIED, UNVERIFIED]))
    assert [c.id for c in chips] == [
        {
            "type": "ai-cite-chip",
            "corpus": "ipv6",
            "page": "8200 §3",
            "start": START,
            "end": END,
            "status": "verified",
            "owner": "",
            "n": 0,
        },
        {
            "type": "ai-cite-chip",
            "corpus": "dis",
            "page": "42",
            "start": -1,
            "end": -1,
            "status": "unverified",
            "owner": "",
            "n": 1,
        },
    ]


def test_two_citations_of_one_page_get_distinct_ids_and_each_opens(monkeypatch):
    other = {**INVALID, "quote": "another invented quote"}
    chips = _chips(citations.citation_chips("rules-cite", [INVALID, other], "R1-1"))
    ids = [c.id for c in chips]
    assert len({json.dumps(i, sort_keys=True) for i in ids}) == 2
    app = dash.Dash(__name__)
    citations.register_citations(app, FakeClient(), "rules-cite")
    body = citations.citation_ids("rules-cite")["body"]
    (key,) = [k for k in app.callback_map if f"{body}.children" in k]
    cite = app.callback_map[key]["callback"].__wrapped__
    opened = []
    monkeypatch.setattr(citations, "open_citation", lambda *args: opened.append(args) or (True, "t", "d", "b"))
    for n, clicked in enumerate(ids):
        clicks = [1 if i == n else 0 for i in range(len(ids))]
        inputs = [{"id": i, "property": "n_clicks", "value": c} for i, c in zip(ids, clicks, strict=True)]
        monkeypatch.setattr(citations, "ctx", type("Ctx", (), {"triggered_id": clicked, "inputs_list": [inputs]}))
        assert cite(clicks) == (True, "t", "d", "b")
    assert [a[1:] for a in opened] == [("dis", "42", -1, -1, "invalid")] * 2


def test_panel_opens_with_page_text():
    client = FakeClient(spec_page=PAGE)
    opened, title, description, body = citations.open_citation(client, "ipv6", "8200 §3", START, END, "verified")
    assert client.calls == [("spec_page", ("ipv6", "8200 §3"))]
    assert opened is True and (title, description) == ("RFC 8200 §3", "IPv6 RFC")
    marks = _find(body, lambda c: type(c).__name__ == "Mark")
    assert [m.children for m in marks] == [QUOTE]
    assert "Invented preamble." in text_of(body) and "Verified" in text_of(body)


def test_dis_page_is_fetched_as_a_number():
    client = FakeClient(spec_page={**PAGE, "corpus": "dis", "page": 42, "label": "DIS p. 42"})
    citations.open_citation(client, "dis", "42", -1, -1, "unverified")
    assert client.calls == [("spec_page", ("dis", 42))]


def test_panel_shows_a_fetch_error_in_its_body():
    client = FakeClient(spec_page=ApiError(404, "no DIS page 42"))
    opened, title, description, body = citations.open_citation(client, "dis", "42", -1, -1, "unverified")
    assert opened is True and "no DIS page 42" in text_of(body)
    assert (title, description) == ("DIS p. 42", "DIS standard")


def test_client_fetches_a_spec_page_with_an_encoded_label():
    seen = []

    def handler(request):
        seen.append(request.url.raw_path.decode())
        return httpx.Response(200, json=PAGE)

    client = ApiClient("http://api", "k", transport=httpx.MockTransport(handler))
    client.spec_page("ipv6", "8200 §3")
    client.spec_page("dis", 42)
    assert seen == ["/spec/ipv6/pages/8200%20%C2%A73", "/spec/dis/pages/42"]


def _rule(**extra):
    return {
        "id": "R1",
        "version": 1,
        "status": "approved",
        "author": "seed",
        "title": "t",
        "cites": ["UC1.1"],
        "applies_to": None,
        "kind": "cross_field",
        "params": {"left": "length", "right": "datagram_length"},
        "critiques": [],
        **extra,
    }


def test_rules_card_shows_chips():
    card = rules_views.rule_card(_rule(resolved_citations=[VERIFIED]))
    (chip,) = _chips(_find(card, lambda c: getattr(c, "className", "") == citations.CHIPS_CLASS)[0])
    assert chip.id["type"] == "rules-cite-chip"
    assert not _find(rules_views.rule_card(_rule()), lambda c: getattr(c, "className", "") == citations.CHIPS_CLASS)


def test_ai_why_rule_stage_and_proposed_rules_show_chips():
    rule = _rule(status="draft", resolved_citations=[UNVERIFIED])
    run = {
        "id": 1,
        "capture_id": 3,
        "status": "done",
        "steps": [],
        "findings": [{"requirement": "UC1.1", "rule_id": "R1", "rule_version": 1, "packets": [], "note": "n"}],
        "proposed": [rule],
    }
    why = ai_views.why_panel(run, [{"id": "UC1.1", "title": "t", "text": "x"}], 0)
    assert '"type": "ai-cite-chip"' in text_of(_find(why, lambda c: "why-rule" in getattr(c, "className", ""))[0])
    assert '"type": "ai-cite-chip"' in text_of(ai_views.proposed_view(run))


def test_compare_explanation_shows_the_rule_chips():
    cites = [VERIFIED]
    panel, _ = compare_views.explanation_view("R1", "because", True, 6, [], citations=cites)
    assert '"type": "compare-cite-chip"' in text_of(panel)
    rows = compare_views.results_rows(
        {
            "capture_id": 6,
            "verdicts": [
                {"rule_id": "R1", "rule_version": 1, "outcome": "fail", "checked": 1, "failed": 1, "detail": "d"}
            ],
        },
        [_rule(resolved_citations=cites)],
    )
    assert compare_views.row_citations(rows[0]) == cites


def _app():
    return ui.create_dash(FakeClient(captures=[], requirements=[], models=[], agent_runs=[], rules=[], skills=[]))


@pytest.mark.parametrize(
    ("page", "prefix"), [("policies", "rules-cite"), ("ai", "ai-cite"), ("compare", "compare-cite")]
)
def test_each_page_has_its_own_citation_panel_and_callback(page, prefix):
    app = _app()
    layout = dash.page_registry[page]["layout"]
    query = {"tab": "rules"} if page == "policies" else {}
    ids = _layout_ids(layout(**query) if callable(layout) else layout, set())
    assert set(citations.citation_ids(prefix).values()) <= ids
    others = {"rules-cite", "ai-cite", "compare-cite"} - {prefix}
    assert not any(i.startswith(other) for other in others for i in ids)
    body = citations.citation_ids(prefix)["body"]
    (key,) = [k for k in app.callback_map if f"{body}.children" in k]
    outputs = [str(o) for o in app.callback_map[key]["output"]]
    assert f"{citations.citation_ids(prefix)['panel']}.open" in outputs


@pytest.mark.parametrize("outcome", ["pass", "not_applicable", "not_evaluated", "error"])
def test_compare_any_selected_row_shows_its_rule_chips(outcome):
    row = {
        "rule_id": "R1",
        "outcome": outcome,
        "explanation": "",
        "capture_id": 6,
        "packets": "",
        "citations": json.dumps([VERIFIED]),
    }
    panel, hidden, alert = compare.explain_selected(FakeClient(), 1, [row], [0], False)
    assert hidden is True and alert is None
    assert '"type": "compare-cite-chip"' in text_of(panel) and "Where R1 comes from" in text_of(panel)
    assert "Failing packets" not in text_of(panel)


def test_compare_row_without_citations_says_so():
    row = {"rule_id": "R1", "outcome": "pass", "explanation": "", "citations": "[]"}
    panel, hidden, _ = compare.explain_selected(FakeClient(), 1, [row], [0], False)
    assert compare_views.NO_SOURCE in text_of(panel) and hidden is True


def test_compare_failing_row_keeps_packets_citations_and_explain():
    row = {
        "rule_id": "R1",
        "outcome": "fail",
        "explanation": "",
        "capture_id": 6,
        "packets": "4",
        "citations": json.dumps([VERIFIED]),
    }
    panel, hidden, _ = compare.explain_selected(FakeClient(), 1, [row], [0], False)
    text = text_of(panel)
    assert hidden is False and "compare-packet" in text and "compare-cite-chip" in text
