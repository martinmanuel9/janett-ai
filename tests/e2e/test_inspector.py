"""The packet inspector in the browser: sections for each protocol, bytes on request, and no selection by inspecting."""

import re

import httpx
import pytest
from playwright.sync_api import expect

from janett_ai.ui.pages import manual
from tests.e2e.conftest import API_KEY, assert_no_dash_errors, open_row, select_row

HEX = re.compile(r"^\s*([0-9a-f]{2}[ \n]*)+$")


def test_inspecting_a_packet_doesnt_select_it_for_a_flag(page, api_url):
    r = httpx.post(f"{api_url}/captures/hello-world/UC1.4", headers={"X-API-Key": API_KEY})
    assert r.status_code == 200, r.text
    page.goto(f"/manual?capture={r.json()['id']}&usecase=UC1.4")
    page.locator("#manual-start").click()
    row = page.locator('#manual-grid .ag-center-cols-container .ag-row[row-id="3"]')
    expect(row).to_be_visible()

    row.get_by_role("button", name="Inspect packet 3").click()
    panel = page.locator("#manual-inspector-panel")
    expect(panel).to_contain_text("Packet 3")
    expect(panel).to_contain_text("Entity State (1)")
    expect(page.locator("#manual-selection")).to_have_text("No packets selected.")
    expect(row).not_to_have_class("ag-row-selected")

    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()
    page.locator("#manual-pass").click()
    expect(page.locator("#manual-message")).to_have_text(manual.NO_SELECTION)
    expect(page.locator("#manual-flags-list")).to_have_text(manual.NO_VERDICTS)

    # A click on any other cell opens the popup too, and still selects nothing; only the checkbox selects.
    open_row(page, 3)
    expect(panel).to_contain_text("Packet 3")
    expect(page.locator("#manual-selection")).to_have_text("No packets selected.")
    page.keyboard.press("Escape")
    select_row(page, 3)
    expect(page.locator("#manual-selection")).to_have_text("1 packet selected.")
    expect(panel).to_be_hidden()
    assert_no_dash_errors(page)


def test_the_popup_marks_verdicts_and_moves_through_the_rows(page, api_url):
    r = httpx.post(f"{api_url}/captures/hello-world/UC1.4", headers={"X-API-Key": API_KEY})
    capture_id = r.json()["id"]
    page.goto(f"/manual?capture={capture_id}&usecase=UC1.4")
    page.locator("#manual-start").click()
    row = '#manual-grid .ag-center-cols-container .ag-row[row-id="{}"]'
    expect(page.locator(row.format(0))).to_be_visible()

    open_row(page, 0)
    panel = page.locator("#manual-inspector-panel")
    expect(panel).to_contain_text("Packet 0")
    expect(panel).to_contain_text("Not reviewed for UC1.4.")
    # The verdict inputs are in the popup, and a fail waits for a reason.
    expect(panel.locator("#manual-pop-fail")).to_be_disabled()
    # A field label picks the field.
    panel.locator(".inspector-field-pick", has_text="PDU type").first.click()
    expect(panel.locator("#manual-pop-field")).to_contain_text("pdu_type")
    panel.locator("#manual-pop-reason").fill("Length is wrong")
    panel.locator("#manual-pop-fail").click()

    # The verdict shows in the table at once, and the popup moves on, with the reason and field cleared.
    expect(page.locator(row.format(0)).locator('[col-id="verdict"]')).to_have_text("Fail")
    expect(page.locator("#manual-flags-list")).to_contain_text("Length is wrong")
    expect(panel).to_contain_text("Packet 1")
    expect(panel.locator("#manual-pop-reason")).to_have_value("")
    panel.locator("#manual-pop-pass").click()
    expect(page.locator(row.format(1)).locator('[col-id="verdict"]')).to_have_text("Pass")
    expect(panel).to_contain_text("Packet 2")

    # The arrow keys move through the rows; Previous shows a verdict, which Pass replaces.
    page.keyboard.press("ArrowLeft")
    expect(panel).to_contain_text("Packet 1")
    expect(panel.locator("#manual-pop-current")).to_contain_text("Pass for UC1.4")
    page.keyboard.press("ArrowLeft")
    expect(panel).to_contain_text("Packet 0")
    expect(panel.locator("#manual-pop-current")).to_contain_text("Fail for UC1.4")
    panel.locator("#manual-pop-pass").click()
    expect(page.locator(row.format(0)).locator('[col-id="verdict"]')).to_have_text("Pass")
    page.locator("#manual-inspector-previous").click()
    expect(panel).to_contain_text("Packet 0")
    panel.locator("#manual-pop-remove").click()
    expect(panel.locator("#manual-pop-current")).to_contain_text("Not reviewed for UC1.4.")
    expect(page.locator(row.format(0)).locator('[col-id="verdict"]')).to_have_text("")

    # Typing in the reason never moves the popup.
    panel.locator("#manual-pop-reason").fill("abc")
    panel.locator("#manual-pop-reason").press("ArrowLeft")
    expect(panel).to_contain_text("Packet 0")
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()
    assert_no_dash_errors(page)


DIS_SECTIONS = ["Capture", "PDU header", "PDU body"]
IPV6_SECTIONS = ["Capture", "IPv6 header", "Extension headers", "Upper layer", "Derived"]


def _hello_capture(api_url: str, requirement_id: str) -> int:
    r = httpx.post(f"{api_url}/captures/hello-world/{requirement_id}", headers={"X-API-Key": API_KEY})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _inspect(page, capture_id: int, usecase: str, packet: int):
    page.goto(f"/manual?capture={capture_id}&usecase={usecase}")
    page.locator("#manual-start").click()
    row = page.locator(f'#manual-grid .ag-center-cols-container .ag-row[row-id="{packet}"]')
    row.get_by_role("button", name=f"Inspect packet {packet}").click()
    panel = page.locator("#manual-inspector-panel")
    expect(panel).to_contain_text(f"Packet {packet}")
    return panel


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_packet_inspector(page, api_url, theme):
    cases = [("UC1.4", "DIS", DIS_SECTIONS), ("IP6.3", "IPv6", IPV6_SECTIONS)]
    for usecase, protocol, titles in cases:
        panel = _inspect(page, _hello_capture(api_url, usecase), usecase, 3)
        expect(panel.locator("summary").filter(has_text=re.compile("^(?!Show bytes)"))).to_have_text(titles)
        # Show bytes reveals hex, which is closed until you ask.
        bytes_toggle = panel.get_by_text("Show bytes").first
        expect(bytes_toggle).to_be_visible()
        expect(panel.locator("pre").first).to_be_hidden()
        bytes_toggle.click()
        expect(panel.locator("pre").first).to_be_visible()
        expect(panel.locator("pre").first).to_have_text(HEX, timeout=5_000)
        # The selection stays empty for either protocol.
        expect(page.locator("#manual-selection")).to_have_text("No packets selected.")
