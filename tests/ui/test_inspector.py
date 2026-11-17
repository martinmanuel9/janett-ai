"""Tests for the packet inspector: its panel on each page, its view of a packet, and the packet chips."""

from pathlib import Path

import dash
import pytest

from janett_ai.ui import app as ui
from janett_ai.ui import inspector
from janett_ai.ui.client import ApiError
from janett_ai.ui.pages import ai_views, compare_views, manual
from tests.ui.test_callbacks import FakeClient, _layout_ids, text_of

PACKET = {
    "index": 4,
    "protocol": "dis",
    "sections": [
        {
            "key": "capture",
            "title": "Capture",
            "fields": [{"name": "src", "label": "Sender", "value": "10.0.0.1:3000", "raw": "10.0.0.1:3000"}],
            "hex": None,
        },
        {
            "key": "header",
            "title": "PDU header",
            "fields": [{"name": "pdu_type", "label": "PDU type", "value": "Entity State (1)", "raw": 1}],
            "hex": "07 01 01 01 00 00 00 00 00 90 00 00",
        },
        {
            "key": "body",
            "title": "PDU body",
            "fields": [{"name": "marking", "label": "Marking", "value": "ALPHA", "raw": "ALPHA"}],
            "hex": "00 01",
        },
    ],
}


def _find(component, predicate, found=None):
    found = [] if found is None else found
    if predicate(component):
        found.append(component)
    children = getattr(component, "children", None)
    for child in children if isinstance(children, list | tuple) else [children]:
        if hasattr(child, "to_plotly_json"):
            _find(child, predicate, found)
    return found


def _app():
    return ui.create_dash(FakeClient(captures=[], requirements=[], models=[], agent_runs=[], rules=[], skills=[]))


@pytest.mark.parametrize(("page", "prefix"), [("manual", "manual"), ("ai", "ai"), ("compare", "compare")])
def test_each_page_has_its_own_inspector(page, prefix):
    _app()
    layout = dash.page_registry[page]["layout"]
    ids = _layout_ids(layout() if callable(layout) else layout, set())
    assert set(inspector.inspector_ids(prefix).values()) <= ids
    others = {"manual", "ai", "compare"} - {prefix}
    assert not any(i.startswith(f"{other}-inspector") for other in others for i in ids)


@pytest.mark.parametrize("prefix", ["manual", "ai", "compare"])
def test_each_inspector_has_its_own_callback(prefix):
    app = _app()
    body = inspector.inspector_ids(prefix)["body"]
    (key,) = [k for k in app.callback_map if f"{body}.children" in k]
    inputs = [i["id"] for i in app.callback_map[key]["inputs"]]
    assert inspector.inspector_ids(prefix)["close"] in inputs
    # Only Manual review has a grid, whose packet numbers write to the pick store.
    assert (inspector.inspector_ids(prefix)["pick"] in inputs) == (prefix == "manual")


def test_packet_view_opens_the_header_and_hides_bytes_behind_a_toggle():
    view = inspector.packet_view(PACKET)
    sections = _find(view, lambda c: getattr(c, "className", "") and "inspector-section" in c.className)
    assert [s.open for s in sections] == [False, True, False]
    text = text_of(view)
    assert "Show bytes" in text and "07 01 01 01" in text
    pres = _find(view, lambda c: type(c).__name__ == "Pre")
    assert len(pres) == 2  # the capture section has no bytes


def test_packet_view_shows_the_raw_value_only_when_it_differs():
    text = text_of(inspector.packet_view(PACKET))
    assert "Entity State (1)" in text and "Raw 1" in text
    assert "Raw ALPHA" not in text and "Raw 10.0.0.1:3000" not in text


def test_packet_view_never_marks_a_value_as_wrong():
    text = text_of(inspector.packet_view(PACKET))
    for hint in ("red-", "amber-", "emerald-", "wrong", "fault", "invalid"):
        assert hint not in text


def test_open_packet_fetches_the_sections():
    client = FakeClient(packet=PACKET)
    hidden, title, body = inspector.open_packet(client, 9, 4)
    assert client.calls == [("packet", (9, 4))]
    assert hidden is False and "Packet 4" in text_of(title)
    assert "PDU header" in text_of(body)


def test_open_packet_shows_an_api_error_in_the_panel():
    hidden, _title, body = inspector.open_packet(FakeClient(packet=ApiError(404, "no packet 999")), 9, 999)
    assert hidden is False and "no packet 999" in text_of(body)


def test_only_a_packet_number_opens_the_inspector():
    """Only the packet-number links write the pick store; an empty or odd pick opens nothing."""
    assert inspector.clicked_packet({"index": 7, "timestamp": 1}) == 7
    assert inspector.clicked_packet({"index": "7"}) is None
    assert inspector.clicked_packet({}) is None
    assert inspector.clicked_packet(None) is None


def test_packet_numbers_in_the_grid_render_as_links_that_dont_select_the_row():
    (capture, *_) = manual.grid_columns([UC14], "UC1.4", False)
    (index,) = [c for c in capture["children"] if c["field"] == "index"]
    assert index["cellRenderer"] == inspector.PACKET_RENDERER
    # Every packet number looks the same, so the link never hints at a planted fault.
    pick = inspector.inspector_ids("manual")["pick"]
    assert index["cellRendererParams"] == {"className": inspector.PACKET_LINK, "pickId": pick}
    assert "cellClassRules" not in index and "cellStyle" not in index
    script = (Path(ui.__file__).parent / "assets" / "dashAgGridComponentFunctions.js").read_text()
    assert f"dagcomponentfuncs.{inspector.PACKET_RENDERER} = " in script
    assert "stopPropagation()" in script and "dash_clientside.set_props(pickId" in script


def test_manual_inspector_listens_to_the_pick_store_not_to_grid_clicks():
    app = _app()
    body = inspector.inspector_ids("manual")["body"]
    (key,) = [k for k in app.callback_map if f"{body}.children" in k]
    props = {(i["id"], i["property"]) for i in app.callback_map[key]["inputs"]}
    assert (inspector.inspector_ids("manual")["pick"], "data") in props
    assert not any(ident == "manual-grid" for ident, _ in props)


def test_packet_chips_carry_the_capture_and_the_packet():
    chips = _find(inspector.packet_chips("ai", 3, [1, 5]), lambda c: isinstance(getattr(c, "id", None), dict))
    assert [c.id for c in chips] == [
        {"type": "ai-packet", "capture": 3, "index": 1, "owner": ""},
        {"type": "ai-packet", "capture": 3, "index": 5, "owner": ""},
    ]
    owned = _find(inspector.packet_chips("ai", 3, [1], "obs-1"), lambda c: isinstance(getattr(c, "id", None), dict))
    assert [c.id["owner"] for c in owned] == ["obs-1"]


def test_ai_why_panel_has_clickable_packet_numbers():
    run = {
        "id": 1,
        "capture_id": 3,
        "status": "done",
        "steps": [],
        "findings": [{"requirement": "UC1.4", "rule_id": "R", "rule_version": 1, "packets": [2, 8], "note": "n"}],
        "proposed": [],
    }
    text = text_of(ai_views.why_panel(run, [{"id": "UC1.4", "title": "t", "text": "x"}], 0))
    assert '"type": "ai-packet", "capture": 3, "index": 8' in text


def test_compare_failing_row_has_clickable_packet_numbers():
    run = {
        "id": 2,
        "capture_id": 6,
        "verdicts": [
            {
                "rule_id": "R",
                "rule_version": 1,
                "outcome": "fail",
                "checked": 9,
                "failed": 1,
                "detail": "d",
                "packets": [4],
            }
        ],
    }
    (row,) = compare_views.results_rows(run, [])
    panel, _ = compare_views.explanation_view(
        row["rule_id"], "why", True, row["capture_id"], compare_views.row_packets(row)
    )
    assert '"type": "compare-packet", "capture": 6, "index": 4' in text_of(panel)


def _leaves(columns):
    return [leaf for group in columns for leaf in group["children"]]


UC14 = {"id": "UC1.4", "protocol": "dis", "fields": ["index", "src", "pdu_type", "length", "datagram_length"]}
IP61 = {"id": "IP6.1", "protocol": "ipv6", "fields": ["index", "src", "version"]}


def test_manual_grid_groups_the_columns_by_section():
    columns = manual.grid_columns([UC14], "UC1.4", False)
    assert [g["groupId"] for g in columns] == ["capture", "header"]  # the body has no chosen field, so it hides
    assert [g["headerName"] for g in columns] == ["Capture", "PDU header"]
    assert [g["openByDefault"] for g in columns] == [False, True]
    assert sorted(leaf["field"] for leaf in _leaves(columns)) == sorted(UC14["fields"])


def test_manual_grid_show_all_adds_every_field_of_the_use_case_protocol():
    from janett_ai.core.records import fields_for

    for requirement in (UC14, IP61):
        columns = manual.grid_columns([requirement], requirement["id"], True)
        leaves = _leaves(columns)
        assert sorted(leaf["field"] for leaf in leaves) == sorted(fields_for(requirement["protocol"]))
        # The use case's fields stay in view when a group folds; the rest show when it opens.
        shown = {leaf["field"] for leaf in leaves if "columnGroupShow" not in leaf}
        assert set(requirement["fields"]) <= shown
    ipv6 = manual.grid_columns([IP61], "IP6.1", True)
    assert [g["groupId"] for g in ipv6] == ["capture", "header", "extensions", "upper", "derived"]
