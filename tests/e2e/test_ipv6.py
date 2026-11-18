"""IPv6 in the browser: the Home switch, the guided hello world, the notebook example, and CSV upload."""

import re
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import expect

from janett_ai.core.ipv6.generate import ipv6_hello_world, notebook_example
from tests.e2e.conftest import assert_no_dash_errors

IPV6_CARDS = ["IP6.1", "IP6.2", "IP6.3", "IP6.4", "IP6.5", "notebook-example"]


def test_home_switches_to_ipv6_and_try_it_opens_the_guided_flow(page):
    page.goto("/?protocol=ipv6")
    ipv6 = page.locator("#home-hello-ipv6")
    expect(ipv6).to_be_visible()
    expect(page.locator("#home-hello-dis")).to_be_hidden()
    for card in IPV6_CARDS:
        expect(ipv6.locator(f'[id="hello-{card}"]')).to_be_visible()
    expect(ipv6.get_by_role("button", name="Try it")).to_have_count(len(IPV6_CARDS))

    # Without the query string, Home shows DIS until you pick IPv6, and then remembers it for the session.
    page.goto("/")
    expect(page.locator("#home-hello-dis")).to_be_visible()
    page.locator("#home-protocol").get_by_text("IPv6", exact=True).click()
    expect(page.locator("#home-hello-ipv6")).to_be_visible()
    page.goto("/")
    expect(page.locator("#home-hello-ipv6")).to_be_visible()
    expect(page.locator("#home-hello-dis")).to_be_hidden()
    # The query string wins over the remembered choice, both ways, and the plain page still remembers IPv6.
    page.goto("/?protocol=dis")
    expect(page.locator("#home-hello-dis")).to_be_visible()
    expect(page.locator("#home-hello-ipv6")).to_be_hidden()
    page.goto("/")
    expect(page.locator("#home-hello-ipv6")).to_be_visible()

    page.locator("#hello-IP6\\.3").get_by_role("button", name="Try it").click()
    page.wait_for_url("**/new?*step=mode*")
    expect(page.locator("#new-summary")).to_contain_text("IPv6")
    expect(page.locator("#new-summary")).to_contain_text("IP6.3")
    page.locator("button", has_text="Manual").first.click()
    page.locator("#new-next").click()
    page.wait_for_url("**/manual?*")
    expect(page.locator("#wizard-banner")).to_be_visible()
    page.locator("#manual-start").click()
    grid = page.locator("#manual-grid")
    expect(grid.locator(".ag-center-cols-container .ag-row").first).to_be_visible()
    expect(grid).to_contain_text("Source is multicast")
    page.wait_for_load_state("networkidle")
    assert_no_dash_errors(page)


PERCENT_100 = re.compile(r"100\s*%")


def _recall(page, column: int):
    """The recall figure in a column of the guided check's Compare row: 1 is manual review, 2 is the agent."""
    cell = page.locator("tr", has_text="This check").locator("td").nth(column)
    cell.scroll_into_view_if_needed()
    return cell.locator("span", has_text="%").first


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_ipv6_hello_world(page, theme):
    (planted,) = ipv6_hello_world("IP6.3")[2]

    page.goto("/?protocol=ipv6")
    page.locator("#hello-IP6\\.3").get_by_role("button", name="Try it").click()
    page.wait_for_url("**/new?*step=mode*")
    page.locator("button", has_text="Both").first.click()
    page.locator("#new-next").click()

    # Manual path: flag the multicast packet and submit.
    page.wait_for_url("**/manual?*")
    page.locator("#manual-start").click()
    for packet in planted.packets:
        page.locator(f'#manual-grid .ag-center-cols-container .ag-row[row-id="{packet}"]').click()
    page.locator("#manual-note").fill("Multicast source")
    page.locator("#manual-fail").click()
    page.locator("#manual-submit").click()
    expect(page.locator("#wizard-text")).to_contain_text("Review submitted")
    page.locator("#wizard-next").click()

    # AI path: the scripted agent runs, then Compare shows both columns.
    page.wait_for_url("**/ai?*")
    expect(page.locator("#agent-model")).to_contain_text("Scripted demo")
    page.locator("#agent-run").click()
    page.wait_for_url("**/runs/*")
    expect(page.locator("#ai-timeline").get_by_text("Finished with 1 finding")).to_be_visible(timeout=30_000)
    page.locator("#wizard-next").click()
    expect(page.locator("#wizard-text")).to_contain_text("approve the rules you trust")
    page.locator("#wizard-next").click()
    page.wait_for_url("**/compare?*")
    expect(_recall(page, 1)).to_have_text(PERCENT_100, timeout=10_000)
    expect(_recall(page, 2)).to_have_text(PERCENT_100, timeout=10_000)


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_notebook_example(page, theme):
    page.goto("/?protocol=ipv6")
    page.locator("#hello-notebook-example").get_by_role("button", name="Try it").click()
    # The notebook example covers every IPv6 requirement, so the wizard opens at the requirement step.
    page.wait_for_url("**/new?*step=usecase*")
    capture_id = parse_qs(urlparse(page.url).query)["capture"][0]

    page.goto(f"/compare?capture={capture_id}")
    page.get_by_role("button", name="Run approved rules").click()
    row = page.locator("tr", has_text="All IPv6 checks")
    expect(row).to_be_visible(timeout=10_000)
    expect(row).to_contain_text("Scored against the CSV's labels")
    # The labels mark 5 packets noncompliant, and the approved rules find all 5.
    score = page.locator("#score-table tbody tr")
    expect(score.locator("td")).to_have_text(["All IPv6 checks", "5", "5", "0"], timeout=10_000)
    # Packets with a missing field count as not evaluated, never as a pass.
    verdicts = page.locator("#results-table")
    expect(verdicts).to_contain_text("Not evaluated")
    expect(verdicts).to_contain_text("not evaluated (missing hop limit)")
    page.wait_for_load_state("networkidle")


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_csv_upload(page, tmp_path, theme):
    csv_file = tmp_path / "notebook-demo.csv"
    csv_file.write_bytes(notebook_example())

    page.goto("/captures")
    page.locator("#upload-protocol").get_by_text("IPv6", exact=True).click()
    # The drop zone drops a file its `accept` list doesn't name. A callback widens that list to include CSV after
    # the click, so wait for it, or the upload is silently ignored.
    file_input = page.locator("#upload input[type=file]")
    expect(file_input).to_have_attribute("accept", re.compile(r"\.csv"))
    file_input.set_input_files(csv_file)
    card = page.locator(".capture-card", has_text="notebook-demo.csv").first
    expect(card).to_contain_text("Labeled", timeout=10_000)
    expect(card).to_contain_text("10 packets")
    expect(card).to_contain_text("IPv6")
    page.wait_for_load_state("networkidle")


SCOPE_IP6_1 = "A check of IP6.1 alone can find only the packets that break IP6.1."


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_notebook_guided_check_explains_its_score(page, theme):
    # The whole guided flow on the notebook: Try it, a requirement, Both, Manual review, AI analysis, and Compare.
    page.goto("/?protocol=ipv6")
    page.locator("#hello-notebook-example").get_by_role("button", name="Try it").click()
    page.wait_for_url("**/new?*step=usecase*")
    note = page.locator("#new-labeled-note")
    expect(note).to_be_visible()
    expect(note).to_contain_text("The labels cover all five IPv6 checks.")
    page.locator("#new-panel-usecase button", has_text="IP6.1").first.click()
    page.locator("#new-next").click()
    page.locator("button", has_text="Both").first.click()
    page.locator("#new-next").click()

    # Manual review: a labeled capture lets a flag go under any IPv6 requirement.
    page.wait_for_url("**/manual?*")
    expect(page.locator("#manual-flag-as-box")).to_be_visible()
    page.locator("#manual-start").click()
    page.locator('#manual-grid .ag-center-cols-container .ag-row[row-id="1"]').click()
    page.locator("#manual-note").fill("Looks wrong")
    page.locator("#manual-fail").click()
    page.locator("#manual-submit").click()
    expect(page.locator("#wizard-text")).to_contain_text("Review submitted")
    expect(page.locator("#manual-score")).to_contain_text("The labels cover all five IPv6 checks.")
    page.locator("#wizard-next").click()

    # AI analysis: the agent checks IP6.1 only, and the score says why it can't find every labeled packet.
    page.wait_for_url("**/ai?*")
    page.locator("#agent-run").click()
    page.wait_for_url("**/runs/*")
    expect(page.locator("#ai-timeline").get_by_text("Finished with 1 finding")).to_be_visible(timeout=30_000)
    expect(page.get_by_text(SCOPE_IP6_1).first).to_be_visible(timeout=10_000)
    page.locator("#wizard-next").click()
    page.locator("#wizard-next").click()

    # Compare: the guided sentence explains the 20 % on both sides.
    page.wait_for_url("**/compare?*")
    expect(_recall(page, 1)).to_have_text(re.compile(r"20\s*%"), timeout=10_000)
    expect(_recall(page, 2)).to_have_text(re.compile(r"20\s*%"), timeout=10_000)
    expect(page.get_by_text(SCOPE_IP6_1).first).to_be_visible()
    page.wait_for_load_state("networkidle")
    assert_no_dash_errors(page)
