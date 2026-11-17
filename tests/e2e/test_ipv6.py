"""IPv6 in the browser: the Home switch shows the IPv6 hello worlds, and one opens the guided flow."""

from playwright.sync_api import expect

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
