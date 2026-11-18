"""The observer and controller roles and citations in the browser: the lanes, the citation panel, and the Rules page."""

import httpx
from playwright.sync_api import expect

from tests.e2e.conftest import API_KEY, assert_no_dash_errors


def _run_scripted_agent(page, api_url: str, requirement_id: str) -> None:
    """Creates the requirement's hello world, runs the scripted agent on it, and waits until the run ends."""
    response = httpx.post(f"{api_url}/captures/hello-world/{requirement_id}", headers={"X-API-Key": API_KEY})
    response.raise_for_status()
    page.goto(f"/ai?capture={response.json()['id']}&usecase={requirement_id}")
    expect(page.locator("#agent-model")).to_contain_text("Scripted demo")
    page.locator("#agent-run").click()
    page.wait_for_url("**/runs/*")
    expect(page.locator("#ai-timeline").get_by_text("Finished with 1 finding")).to_be_visible(timeout=30_000)


def test_ipv6_run_shows_both_lanes_and_citations(page, api_url):
    _run_scripted_agent(page, api_url, "IP6.3")

    timeline = page.locator("#ai-timeline")
    expect(timeline.get_by_text("Round 1", exact=True)).to_be_visible()
    expect(timeline.get_by_text("Decision: Accept", exact=True)).to_be_visible()

    cards = page.locator("#ai-observer .rounded-lg")
    expect(cards.first).to_be_visible(timeout=10_000)
    assert cards.count() >= 1

    chip = page.locator("#ai-observer .citation-chips button").first
    expect(chip).to_be_visible()
    chip.click()
    panel = page.locator("#ai-cite-panel")
    expect(panel).to_be_visible()
    expect(panel.locator("mark")).to_be_visible()
    page.locator("#ai-cite-close").click()
    expect(panel).to_be_hidden()
    assert_no_dash_errors(page)


def test_rules_page_seed_citation_opens_rfc_section(page):
    # Dash renders the rule cards again right after the page opens, which replaces the chips. A click that lands
    # before that render is lost, because Dash drops the callback result of a chip that no longer exists. So wait
    # for the render to finish before clicking.
    with page.expect_response(
        lambda r: "_dash-update-component" in r.url and "..rules-body.children.." in (r.request.post_data or "")
    ):
        page.goto("/policies?tab=rules&protocol=ipv6")
    card = page.locator(".rule-card", has_text="SEED6-SRC-NOT-MULTICAST").first
    chip = card.locator(".citation-chips button").first
    expect(chip).to_contain_text("RFC 4291 §2.7")
    chip.click()
    panel = page.locator("#rules-cite-panel")
    expect(panel).to_be_visible()
    expect(panel).to_contain_text("RFC 4291")
    expect(panel.locator("mark")).to_contain_text("Multicast addresses must not be used as source addresses")
    assert_no_dash_errors(page)


def test_dis_run_without_real_spec_still_finishes(page, api_url):
    # The suite seeds one invented DIS page, so the run can cite it without the licensed standard.
    _run_scripted_agent(page, api_url, "UC1.4")
    expect(page.locator("#ai-timeline").get_by_text("Round 1", exact=True)).to_be_visible()
    run_id = page.url.rstrip("/").rsplit("/", 1)[-1]
    run = httpx.get(f"{api_url}/agent-runs/{run_id}", headers={"X-API-Key": API_KEY}).json()
    assert run["status"] == "done"
