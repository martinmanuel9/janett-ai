"""Browser walkthroughs of the UI. Run them with `uv run pytest -m e2e`.

The servers are shared, so each test that starts an agent run waits for it to end: the API allows one at a time.
"""

import re

import httpx
import pytest
from playwright.sync_api import expect

from janett_ai.core.generate import hello_world
from janett_ai.ui.shell import NAV
from tests.e2e.conftest import API_KEY, assert_no_dash_errors

PERCENT_100 = re.compile(r"100\s*%")
RUN_DONE = re.compile(r"Done")
# The scripted model waits this long before each of its three turns, so a run lasts about 7.5 s.
SLOW_TURN_S = "2.5"


def _hello_capture(api_url: str, requirement_id: str) -> int:
    response = httpx.post(f"{api_url}/captures/hello-world/{requirement_id}", headers={"X-API-Key": API_KEY})
    response.raise_for_status()
    return response.json()["id"]


def _run_agent(page, capture_id: int) -> None:
    page.goto(f"/ai?capture={capture_id}&usecase=UC1.4")
    expect(page.locator("#agent-model")).to_contain_text("Scripted demo")
    page.locator("#agent-run").click()
    page.wait_for_url("**/runs/*")


def _wait_for_run(page) -> None:
    expect(page.locator("#ai-timeline").get_by_text("Finished with 1 finding")).to_be_visible(timeout=30_000)


def test_every_page_loads_without_callback_errors(page):
    for label, path in NAV:
        page.get_by_role("navigation", name="Main").get_by_role("link", name=label, exact=True).click()
        page.wait_for_url(f"**{path}")
        expect(page.locator("#page-title")).to_have_text(label)
        page.wait_for_load_state("networkidle")
        assert_no_dash_errors(page)


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_wizard_end_to_end(page, theme):
    (planted,) = hello_world("UC1.4")[2]

    # 1. Home: Try it on UC1.4 creates the hello world and opens the wizard at Mode.
    page.locator("#hello-UC1\\.4").get_by_role("button", name="Try it").click()
    page.wait_for_url("**/new?*step=mode*")

    # 2. Choose Both, then Start.
    page.locator("button", has_text="Both").first.click()
    page.locator("#new-next").click()

    # 3. Manual review: flag the planted packet and submit.
    page.wait_for_url("**/manual?*")
    page.locator("#manual-start").click()
    for packet in planted.packets:
        page.locator(f'#manual-grid .ag-center-cols-container .ag-row[row-id="{packet}"]').click()
    expect(page.locator("#manual-selection")).not_to_have_text("No packets selected.")
    page.locator("#manual-note").fill("Length is wrong")
    page.locator("#manual-fail").click()
    page.locator("#manual-submit").click()
    expect(page.locator("#wizard-text")).to_contain_text("Review submitted")
    page.locator("#wizard-next").click()

    # 4. AI analysis: run the scripted agent.
    page.wait_for_url("**/ai?*")
    expect(page.locator("#agent-model")).to_contain_text("Scripted demo")
    page.locator("#agent-run").click()
    page.wait_for_url("**/runs/*")
    _wait_for_run(page)
    page.locator("#wizard-next").click()

    # 5. Review: move the proposed rule to review, then approve it.
    expect(page.locator("#wizard-text")).to_contain_text("approve the rules you trust")
    page.get_by_role("button", name="Review", exact=True).click()
    approve = page.get_by_role("button", name="Approve", exact=True)
    expect(approve).to_be_enabled()
    approve.click()
    expect(page.locator("#agent-proposed").get_by_text("Approved", exact=True)).to_be_visible()
    expect(approve).to_be_disabled()
    page.locator("#wizard-next").click()

    # 6. Compare: the AI found the planted fault, and so do the approved rules once they run.
    page.wait_for_url("**/compare?*")
    row = page.locator("tr", has_text="This check")
    ai_cell = row.locator("td").nth(2)
    ai_cell.scroll_into_view_if_needed()
    expect(ai_cell.locator("span", has_text="%").first).to_have_text(PERCENT_100, timeout=10_000)
    page.get_by_role("button", name="Run approved rules").click()
    rules_cell = page.locator("tr", has_text="This check").locator("td").nth(3)
    rules_cell.scroll_into_view_if_needed()
    expect(rules_cell.locator("span", has_text="%").first).to_have_text(PERCENT_100, timeout=10_000)
    page.locator("#wizard-next").click()
    expect(page.locator("#wizard-banner")).to_be_hidden()


def _is_poll(request) -> bool:
    body = request.post_data or ""
    return "_dash-update-component" in request.url and '"agent-poll"' in body and '"n_intervals"' in body


def test_open_raw_stays_open_while_polling(page, api_url, monkeypatch):
    monkeypatch.setenv("JANETT_SCRIPTED_DELAY_S", SLOW_TURN_S)
    _run_agent(page, _hello_capture(api_url, "UC1.4"))

    # The first card is the "Round 1" header, which has no raw view; the second is the first step.
    first = page.locator("#ai-timeline > li").nth(1)
    first.get_by_role("button", name="Show raw").click()
    expect(first.locator("pre")).to_be_visible()
    for _ in range(3):
        with page.expect_request_finished(_is_poll, timeout=5_000):
            pass
    # The run is still going, so those polls re-rendered the timeline.
    expect(page.locator("#agent-run")).to_be_disabled()
    expect(first.locator("pre")).to_be_visible()
    expect(first.get_by_role("button", name="Hide raw")).to_have_attribute("aria-expanded", "true")
    _wait_for_run(page)
    expect(first.locator("pre")).to_be_visible()


_CARD_STATES = """() => Array.from(document.querySelectorAll('#ai-timeline > li')).map((li) => ({
    bare: li.firstElementChild.tagName === 'ARTICLE',
    animations: li.getAnimations({subtree: true}).filter((a) => a.playState === 'running').length,
    transform: getComputedStyle(li.firstElementChild).transform,
    opacity: getComputedStyle(li.firstElementChild).opacity,
}))"""
_STILL = {"bare": True, "animations": 0, "transform": "none", "opacity": "1"}


@pytest.mark.parametrize("context_options", [{"reduced_motion": "reduce"}])
def test_reduced_motion(page, api_url, monkeypatch, context_options):
    monkeypatch.setenv("JANETT_SCRIPTED_DELAY_S", SLOW_TURN_S)
    _run_agent(page, _hello_capture(api_url, "UC1.4"))
    # Sample each time new cards arrive: every card is bare, with no motion wrapper and no animation.
    for count in (2, 4, 6):
        page.wait_for_function(
            f"() => document.querySelectorAll('#ai-timeline > li').length >= {count}", timeout=15_000
        )
        cards = page.evaluate(_CARD_STATES)
        assert cards and all(c == _STILL for c in cards), cards
    _wait_for_run(page)


# The WCAG contrast ratio of an element's text against what's behind it. A canvas turns any CSS color, oklch and
# color-mix included, into sRGB; the backgrounds of the element and its ancestors are layered over white.
_CONTRAST = """(el) => {
    const ctx = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
    const rgba = (css) => {
        ctx.clearRect(0, 0, 1, 1);
        ctx.fillStyle = '#000';
        ctx.fillStyle = css;
        ctx.fillRect(0, 0, 1, 1);
        const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
        return [r, g, b, a / 255];
    };
    const over = (top, under) => [0, 1, 2].map((i) => top[i] * top[3] + under[i] * (1 - top[3])).concat(1);
    const layers = [];
    for (let node = el; node; node = node.parentElement) layers.push(rgba(getComputedStyle(node).backgroundColor));
    const background = layers.reverse().reduce((under, top) => over(top, under), [255, 255, 255, 1]);
    const text = over(rgba(getComputedStyle(el).color), background);
    const luminance = (c) => {
        const [r, g, b] = c.slice(0, 3).map((v) => {
            const s = v / 255;
            return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
        });
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const [hi, lo] = [luminance(text), luminance(background)].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
}"""
AA = 4.5


def _contrast(locator) -> float:
    return locator.evaluate(_CONTRAST)


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_error_alert_is_readable_and_clears_on_navigation(page, theme):
    # Run approved rules with no capture chosen raises the shared alert.
    page.goto("/compare")
    page.get_by_role("button", name="Run approved rules").click()
    alert = page.locator("#alert [role=alert]")
    expect(alert).to_contain_text("Choose a capture first.")
    assert _contrast(alert.locator("span").first) >= AA
    assert _contrast(alert.get_by_role("button", name="Dismiss")) >= AA
    # The alert belongs to the page it came from.
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Home", exact=True).click()
    page.wait_for_url("**/")
    expect(page.locator("#alert [role=alert]")).to_have_count(0)


def test_a_failed_run_shows_in_the_guided_banner(page, api_url, monkeypatch):
    # Nothing listens on port 9, so a local model fails at once.
    monkeypatch.setenv("JANETT_OLLAMA_HOST", "http://127.0.0.1:9")
    page.locator("#hello-UC1\\.4").get_by_role("button", name="Try it").click()
    page.wait_for_url("**/new?*step=mode*")
    page.get_by_role("button", name=re.compile(r"^AI ")).click()
    page.locator("#new-next").click()
    page.wait_for_url("**/ai?*")
    page.locator("#agent-model").click()
    page.get_by_role("option", name="Ornith 1.5 9B (local)").click()
    page.locator("#agent-run").click()
    page.wait_for_url("**/runs/*")

    text = page.locator("#wizard-text")
    expect(text).to_contain_text("The run failed: Can't reach Ollama at http://127.0.0.1:9", timeout=15_000)
    expect(text).to_contain_text("Run agent again")
    expect(text).not_to_contain_text("on it")
    expect(page.locator("#wizard-next")).to_be_disabled()
    assert _contrast(text) >= AA
    note = page.locator("#ai-canvas-note p")
    expect(note).to_contain_text("The run failed")
    assert _contrast(note) >= AA


def test_rag_knowledge_searches_and_filters_standard_requirements(page, e2e_store):
    from janett_ai.core.embeddings import HashEmbedder, embed_pending
    from janett_ai.core.standard import StandardRequirement

    e2e_store.upsert_standard_requirements(
        [
            StandardRequirement(
                requirement_id=f"S-{i}",
                revision=1,
                text=f"Invented amber gauge sentence {i}.",
                level="may" if i % 2 else "shall",
                status="approved",
            )
            for i in range(6)
        ]
        + [
            StandardRequirement(
                requirement_id="S-9", revision=1, text="Invented cobalt dial note.", level="should", status="draft"
            )
        ]
    )
    embed_pending(e2e_store, HashEmbedder(), "standard")
    page.get_by_role("navigation", name="Main").get_by_role("link", name="RAG Knowledge", exact=True).click()
    page.wait_for_url("**/knowledge")
    page.get_by_role("link", name="Standard requirements").click()
    page.wait_for_url("**tab=requirements")
    rows = page.locator("#knowledge-grid .ag-center-cols-container .ag-row")
    expect(rows).to_have_count(7)
    expect(page.locator("#knowledge-range")).to_have_text(re.compile(r"Showing 1.7 of 7"))

    # Search: the ranked label says "best matches", not an exact count.
    page.locator("#knowledge-q").fill("cobalt dial")
    page.locator("#knowledge-q").press("Enter")
    expect(page.locator("#knowledge-range")).to_contain_text("of the best matches")
    expect(page.locator("#knowledge-grid")).to_contain_text("S-9")

    # Filter to shall: only the shall rows remain.
    page.locator("#knowledge-q").fill("")
    page.locator("#knowledge-q").press("Enter")
    page.locator("#knowledge-level").click()
    page.get_by_role("option", name="shall", exact=True).click()
    expect(rows).to_have_count(3)
    expect(page.locator("#knowledge-grid")).not_to_contain_text("S-9")
    page.wait_for_load_state("networkidle")
    assert_no_dash_errors(page)

    # New check: each requirement card lists related standard requirements, with the text on hover.
    page.goto("/new?step=usecase")
    related = page.get_by_text("Related standard requirements").first
    expect(related).to_be_visible(timeout=15_000)
    expect(page.locator("[title^='Invented']").first).to_be_attached()
    page.wait_for_load_state("networkidle")
    assert_no_dash_errors(page)


def test_manual_review_marks_pass_and_fail_with_a_reason(page, api_url):
    capture_id = _hello_capture(api_url, "UC1.4")
    page.goto(f"/manual?capture={capture_id}&usecase=UC1.4")
    page.locator("#manual-start").click()
    row = '#manual-grid .ag-center-cols-container .ag-row[row-id="{}"]'

    # A fail waits for a reason.
    page.locator(row.format(2)).click()
    expect(page.locator("#manual-fail")).to_be_disabled()
    page.locator("#manual-note").fill("   ")
    expect(page.locator("#manual-fail")).to_be_disabled()
    page.locator("#manual-note").fill("Length is wrong")
    page.locator("#manual-fail").click()
    expect(page.locator("#manual-flags-list")).to_contain_text("Length is wrong")
    expect(page.locator(row.format(2)).locator('[col-id="verdict"]')).to_have_text("Fail")

    page.locator(row.format(3)).click()
    page.locator("#manual-pass").click()
    expect(page.locator(row.format(3)).locator('[col-id="verdict"]')).to_have_text("Pass")

    page.locator("#manual-submit").click()
    expect(page.locator("#manual-score")).to_contain_text("Review submitted")
    expect(page.locator("#manual-score")).to_contain_text("Passes on clean packets")

    page.goto(f"/compare?capture={capture_id}&usecase=UC1.4")
    expect(page.locator("#compare-table")).to_contain_text("Your reason: Length is wrong")
