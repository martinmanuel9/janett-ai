"""The packet inspector in the browser: sections for each protocol, bytes on request, and no selection by inspecting."""

import re

import httpx
import pytest
from playwright.sync_api import expect

from janett_ai.ui.pages import manual
from tests.e2e.conftest import API_KEY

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

    page.locator("#manual-inspector-close").click()
    expect(panel).to_be_hidden()
    page.locator("#manual-pass").click()
    expect(page.locator("#manual-message")).to_have_text(manual.NO_SELECTION)
    expect(page.locator("#manual-flags-list")).to_have_text(manual.NO_VERDICTS)

    # Any other cell still selects the row, and leaves the inspector closed.
    row.locator('[col-id="src"]').click()
    expect(page.locator("#manual-selection")).to_have_text("1 packet selected.")
    expect(panel).to_be_hidden()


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
