"""The packet inspector in the browser: a packet number opens it without selecting the packet's row."""

import httpx
from playwright.sync_api import expect

from janett_ai.ui.pages import manual
from tests.e2e.conftest import API_KEY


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
    page.locator("#manual-flag").click()
    expect(page.locator("#manual-message")).to_have_text(manual.NO_SELECTION)
    expect(page.locator("#manual-flags-list")).to_have_text(manual.NO_FLAGS)

    # Any other cell still selects the row, and leaves the inspector closed.
    row.locator('[col-id="src"]').click()
    expect(page.locator("#manual-selection")).to_have_text("1 packet selected.")
    expect(panel).to_be_hidden()
