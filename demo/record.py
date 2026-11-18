"""Records a demo of one requirement: the manual review, then the AI Enabler, then the comparison.

Run it against a demo stack with the real model:

    uv run python demo/record.py UC1.1 --url http://127.0.0.1:18050 --out demo/output/uc1.1/take1

It writes `raw.webm`, the browser recording, and `marks.json`, the times (in seconds from the start of the
recording) of each scene and of the stretches spent waiting on the model, which `demo/edit.py` speeds up.

The recording can show licensed standard text, so `demo/output/` stays out of git.
"""

import argparse
import json
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from playwright.sync_api import Locator, Page, expect, sync_playwright


@dataclass(frozen=True)
class Demo:
    """What one demo reviews: the requirement, its planted packets, the field that shows the fault, and the reason."""

    requirement: str
    title: str
    packets: int
    planted: tuple[int, ...]
    field: str
    reason: str


DEMOS = {
    "UC1.1": Demo(
        requirement="UC1.1",
        title="DIS: protocol version consistency",
        packets=12,
        planted=(2, 5, 8, 11),
        field="protocol_version",
        reason="Protocol version is 6; the other packets use 7.",
    ),
    "IP6.4": Demo(
        requirement="IP6.4",
        title="IPv6: payload length matches the payload",
        packets=12,
        planted=(2,),
        field="payload_length",
        reason="Payload length says 20 bytes, but 16 were captured.",
    ),
}

WIDTH, HEIGHT = 1920, 1080

# A caption bar, a step label, and a cursor that moves to each control before it's used. Playwright's recording
# doesn't draw the real pointer.
OVERLAY = """
(() => {
  const install = () => {
    if (document.getElementById('demo-caption')) return;
    const style = document.createElement('style');
    style.textContent = `
      #demo-caption { position: fixed; left: calc(50% + 110px); top: 10px; transform: translateX(-50%);
        z-index: 2147483647; max-width: 1240px; white-space: nowrap; padding: 10px 24px; border-radius: 12px;
        background: rgba(12, 10, 24, 0.92); border: 1px solid rgba(167, 139, 250, 0.6); color: #f5f3ff;
        font: 600 23px/1.3 Inter, system-ui, sans-serif;
        text-align: center; box-shadow: 0 12px 40px rgba(0,0,0,0.45); transition: opacity 250ms; pointer-events: none; }
      #demo-step { position: fixed; top: 18px; right: 24px; z-index: 2147483647; padding: 8px 16px;
        border-radius: 999px; background: #7c3aed; color: white; font: 700 18px Inter, system-ui, sans-serif;
        letter-spacing: 0.02em; pointer-events: none; }
      #demo-speed { position: fixed; top: 64px; right: 24px; z-index: 2147483647;
        padding: 6px 14px; border-radius: 999px; background: rgba(245, 158, 11, 0.95); color: #1c1917;
        font: 700 18px Inter, system-ui, sans-serif; pointer-events: none; display: none; }
      #demo-cursor { position: fixed; left: 0; top: 0; width: 26px; height: 26px; z-index: 2147483647;
        pointer-events: none; transition: transform 550ms cubic-bezier(.2,.7,.2,1); }
      #demo-cursor.down svg { transform: scale(0.82); }
    `;
    document.head.appendChild(style);
    const caption = document.createElement('div');
    caption.id = 'demo-caption';
    caption.style.opacity = '0';
    const step = document.createElement('div');
    step.id = 'demo-step';
    step.style.display = 'none';
    const speed = document.createElement('div');
    speed.id = 'demo-speed';
    const cursor = document.createElement('div');
    cursor.id = 'demo-cursor';
    cursor.innerHTML = '<svg width="26" height="26" viewBox="0 0 24 24"><path d="M3 2l7 19 2.6-7.4L20 11z" ' +
      'fill="white" stroke="#111" stroke-width="1.5" stroke-linejoin="round"/></svg>';
    document.body.append(caption, step, speed, cursor);
    const saved = window.sessionStorage.getItem('demo-state');
    if (saved) {
      const s = JSON.parse(saved);
      window.__demo.caption(s.caption || '');
      window.__demo.step(s.step || '');
      window.__demo.move(s.x || 960, s.y || 540, true);
    }
  };
  const save = (patch) => {
    const s = JSON.parse(window.sessionStorage.getItem('demo-state') || '{}');
    window.sessionStorage.setItem('demo-state', JSON.stringify({...s, ...patch}));
  };
  window.__demo = {
    caption: (text) => {
      const el = document.getElementById('demo-caption');
      if (!el) return;
      el.textContent = text;
      el.style.opacity = text ? '1' : '0';
      save({caption: text});
    },
    step: (text) => {
      const el = document.getElementById('demo-step');
      if (!el) return;
      el.textContent = text;
      el.style.display = text ? 'block' : 'none';
      save({step: text});
    },
    speed: (text) => {
      const el = document.getElementById('demo-speed');
      if (el) { el.textContent = text; el.style.display = text ? 'block' : 'none'; }
    },
    move: (x, y, instant) => {
      const el = document.getElementById('demo-cursor');
      if (!el) return;
      if (instant) el.style.transition = 'none';
      el.style.transform = `translate(${x}px, ${y}px)`;
      if (instant) { el.offsetHeight; el.style.transition = ''; }
      save({x, y});
    },
    press: (down) => document.getElementById('demo-cursor')?.classList.toggle('down', down),
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', install);
  else install();
})();
"""


class Recorder:
    """Drives the page like a person: captions, a visible cursor, pauses to read, and marks for the editor."""

    def __init__(self, page: Page, start: float):
        self.page = page
        self.start = start
        self.marks: list[dict] = []

    def now(self) -> float:
        return round(time.monotonic() - self.start, 2)

    def mark(self, kind: str, label: str = "") -> None:
        self.marks.append({"t": self.now(), "kind": kind, "label": label})

    def caption(self, text: str, hold: float = 0.0) -> None:
        self.page.evaluate("t => window.__demo && window.__demo.caption(t)", text)
        if hold:
            self.pause(hold)

    def step(self, text: str) -> None:
        self.page.evaluate("t => window.__demo && window.__demo.step(t)", text)
        self.mark("scene", text)

    def pause(self, seconds: float) -> None:
        self.page.wait_for_timeout(int(seconds * 1000))

    def point(self, target: Locator) -> None:
        target.scroll_into_view_if_needed()
        box = target.bounding_box()
        if box is None:
            return
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        self.page.evaluate("([x, y]) => window.__demo && window.__demo.move(x, y)", [x, y])
        self.pause(0.65)

    def click(self, target: Locator, after: float = 0.6) -> None:
        self.point(target)
        self.page.evaluate("() => window.__demo && window.__demo.press(true)")
        target.click()
        self.page.evaluate("() => window.__demo && window.__demo.press(false)")
        self.pause(after)

    def type(self, target: Locator, text: str) -> None:
        self.click(target, after=0.2)
        target.press_sequentially(text, delay=28)
        self.pause(0.4)

    def scroll_to(self, target: Locator, after: float = 1.0) -> None:
        target.scroll_into_view_if_needed()
        self.pause(after)


def manual_review(r: Recorder, demo: Demo) -> None:
    page = r.page
    r.step("1 · Manual review")
    r.caption(f"A tester checks {demo.requirement} by hand, one packet at a time.", 3.0)
    r.click(page.locator("#manual-start"), after=1.2)
    row = page.locator('#manual-grid .ag-center-cols-container .ag-row[row-id="0"] [col-id="src"]')
    expect(row).to_be_visible(timeout=15_000)
    r.caption("Select a packet to open it in a popup, with the verdict controls beside it.", 2.5)
    r.click(row, after=1.0)
    panel = page.locator("#manual-inspector-panel")
    expect(panel).to_contain_text("Packet 0")
    pick = panel.locator(f'[id*=\'"name":"{demo.field}"\'][id*="field-pick"]').first
    for packet in range(demo.packets):
        expect(panel).to_contain_text(f"Packet {packet}")
        careful = packet < 3 or packet in demo.planted
        if packet in demo.planted:
            r.caption(f"Packet {packet} breaks the requirement: pick the field, give a reason, mark it Fail.")
            r.point(panel.locator(f'[id*=\'"name":"{demo.field}"\']').first)
            r.pause(1.2)
            r.click(pick, after=0.4)
            r.type(panel.locator("#manual-pop-reason"), demo.reason)
            r.click(panel.locator("#manual-pop-fail"), after=1.0)
        else:
            if careful:
                r.caption(f"Packet {packet} looks right: mark it Pass, and the popup moves on.")
                r.point(panel.locator(f'[id*=\'"name":"{demo.field}"\']').first)
                r.pause(1.0)
            else:
                r.caption("Keep going through the capture.")
            r.click(panel.locator("#manual-pop-pass"), after=0.5 if not careful else 0.9)
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()
    r.caption(f"Every packet has a verdict: {len(demo.planted)} fail, the rest pass.", 2.5)
    r.click(page.locator("#manual-submit"), after=1.5)
    r.scroll_to(page.locator("#manual-score"), after=1.0)
    r.caption("Submitting scores the review against the planted faults.", 3.5)
    page.evaluate("window.scrollTo({top: 0, behavior: 'smooth'})")
    r.pause(1.0)
    r.click(page.locator("#wizard-next"), after=1.0)


def ai_enabler(r: Recorder, demo: Demo) -> list[str]:
    """Runs the agent and waits for it. Returns the IDs of the rules behind its findings."""
    page = r.page
    page.wait_for_url("**/ai?*")
    r.step("2 · AI Enabler")
    r.caption("Now the AI Enabler checks the same capture with a local model.", 3.0)
    r.point(page.locator("#agent-model"))
    r.pause(1.0)
    r.click(page.locator("#agent-run"), after=1.0)
    page.wait_for_url("**/runs/*")
    r.caption("The observer reads the capture and the standard, and states what it expects.", 0.5)
    r.mark("wait_start", "model")
    page.evaluate("() => window.__demo && window.__demo.speed('4× speed')")
    run_button = page.locator("#agent-run")
    observer = page.locator("#ai-observer")
    timeline = page.locator("#ai-timeline")
    shown_planning = shown_review = False
    deadline = time.monotonic() + 15 * 60
    while run_button.is_disabled():
        if time.monotonic() > deadline:
            raise TimeoutError("the agent run took more than 15 minutes")
        if not shown_planning and timeline.locator("li").count() > 2:
            shown_planning = True
            r.caption("The controller proposes rules, and code trial-runs each one.")
            r.scroll_to(timeline, after=0.5)
        if not shown_review and observer.locator(".observer-card").count() > 0:
            shown_review = True
            r.caption("The observer reviews packets against the verdicts; a second model checks it.")
            r.scroll_to(observer.locator(".observer-card").first, after=0.5)
        r.pause(2.0)
    page.evaluate("() => window.__demo && window.__demo.speed('')")
    r.mark("wait_end", "model")
    page.evaluate("window.scrollTo({top: 0, behavior: 'smooth'})")
    r.pause(1.0)
    r.caption("The run is done. Code decided every verdict; the AI only proposed.", 3.0)
    findings = page.locator("#ai-findings button")
    rules = sorted({text.split()[0] for text in findings.all_inner_texts() if text.strip()})
    if findings.count():
        r.click(findings.first, after=1.0)
        r.scroll_to(page.locator("#ai-why"), after=0.5)
        r.caption("Each finding traces back to the requirement, the rule, and its packets.", 4.0)
    else:
        r.scroll_to(page.locator("#ai-findings"), after=0.5)
        r.caption("This run reported no findings.", 3.0)
    page.evaluate("window.scrollTo({top: 0, behavior: 'smooth'})")
    r.pause(1.0)
    r.click(page.locator("#wizard-next"), after=1.0)
    return rules


def approve_and_compare(r: Recorder, rules: list[str]) -> None:
    """Approves the proposed rules behind the run's findings, then shows Compare."""
    page = r.page
    r.step("3 · Approve and compare")
    proposed = page.locator("#agent-proposed")
    r.scroll_to(proposed, after=0.5)
    r.caption("A proposed rule decides nothing until a person approves it.", 2.5)
    for rule in rules:
        card = (
            proposed.locator("div", has=page.get_by_text(f"{rule} v", exact=False))
            .filter(has=page.get_by_role("button", name="Review", exact=True))
            .last
        )
        if not card.count():
            continue
        r.click(card.get_by_role("button", name="Review", exact=True), after=1.0)
        approve = card.get_by_role("button", name="Approve", exact=True)
        expect(approve).to_be_enabled(timeout=10_000)
        r.click(approve, after=1.5)
    page.evaluate("window.scrollTo({top: 0, behavior: 'smooth'})")
    r.pause(0.8)
    r.click(page.locator("#wizard-next"), after=1.0)
    page.wait_for_url("**/compare?*", timeout=20_000)
    r.caption("Compare puts the manual review beside the AI Enabler.", 3.5)
    run_rules = page.get_by_role("button", name="Run approved rules")
    if run_rules.count():
        r.click(run_rules, after=2.0)
    r.scroll_to(page.locator("#compare-table"), after=1.0)
    r.caption("The approved rules now decide this requirement on every capture.", 4.0)
    r.caption("")
    r.pause(1.0)


def record(demo: Demo, url: str, out: Path, chromium: str | None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    video_dir = out / "video"
    shutil.rmtree(video_dir, ignore_errors=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chromium) if chromium else p.chromium.launch()
        context = browser.new_context(
            viewport={"width": WIDTH, "height": HEIGHT},
            record_video_dir=str(video_dir),
            record_video_size={"width": WIDTH, "height": HEIGHT},
            color_scheme="dark",
            base_url=url,
        )
        context.add_init_script(OVERLAY)
        page = context.new_page()
        r = Recorder(page, time.monotonic())
        r.mark("scene", "start")
        try:
            page.goto("/", wait_until="networkidle")
            r.step("Janett AI")
            r.caption(f"{demo.title}: from manual review to the AI Enabler.", 3.5)
            if demo.requirement.startswith("IP6"):
                r.caption("Switch Home to IPv6 to see the IPv6 requirements.", 1.5)
                r.click(page.locator("#home-protocol").get_by_text("IPv6", exact=True), after=1.0)
            hello = page.locator(f"#hello-{demo.requirement.replace('.', chr(92) + '.')}")
            r.scroll_to(hello, after=0.8)
            r.caption(f"Start from {demo.requirement}'s hello world: a small capture with a planted fault.", 2.5)
            r.click(hello.get_by_role("button", name="Try it"), after=1.0)
            page.wait_for_url("**/new?*step=mode*")
            r.caption("Choose Both: review it by hand, then let the AI Enabler check it.", 2.5)
            r.click(page.locator("button", has_text="Both").first, after=0.5)
            r.click(page.locator("#new-next"), after=1.0)
            page.wait_for_url("**/manual?*")
            manual_review(r, demo)
            rules = ai_enabler(r, demo)
            approve_and_compare(r, rules)
            r.mark("scene", "end")
        finally:
            context.close()
            browser.close()
    (raw,) = video_dir.glob("*.webm")
    raw.replace(out / "raw.webm")
    shutil.rmtree(video_dir, ignore_errors=True)
    (out / "marks.json").write_text(json.dumps({"requirement": demo.requirement, "marks": r.marks}, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("requirement", choices=sorted(DEMOS))
    parser.add_argument("--url", default="http://127.0.0.1:18050")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--chromium", help="A Chromium executable, when Playwright's own isn't installed.")
    args = parser.parse_args()
    record(DEMOS[args.requirement], args.url, args.out, args.chromium)


if __name__ == "__main__":
    main()
