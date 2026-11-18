"""Renders a demo's intro and end card as videos: animated title scenes, drawn frame by frame in Chromium.

    uv run python demo/cards.py UC1.1 --out demo/output/uc1.1 --background demo/output/background.png

Every frame is a pure function of time, so the render is the same on every run. The cards use the app's own
stylesheet, for its Inter font and colors, from the demo stack's UI. `--background` is an image behind every scene;
without one, the cards use a plain gradient.
"""

import argparse
import base64
import json
import subprocess
from pathlib import Path

from playwright.sync_api import sync_playwright

FPS = 30
WIDTH, HEIGHT = 1920, 1080

CARDS = {
    "UC1.1": {
        "protocol": "DIS",
        "requirement": "UC1.1",
        "title": "Protocol version consistency",
        "facts": ["12 DIS packets", "4 planted faults", "1 local model"],
    },
    "IP6.4": {
        "protocol": "IPv6",
        "requirement": "IP6.4",
        "title": "Payload length matches the payload",
        "facts": ["12 IPv6 packets", "1 planted fault", "1 local model"],
    },
}

# Each scene: when it starts and ends, in seconds. Text appears, settles, and holds long enough to read.
INTRO = [
    {"start": 0.0, "end": 3.6, "kind": "hook"},
    {"start": 3.6, "end": 8.4, "kind": "brand"},
    {"start": 8.4, "end": 15.6, "kind": "steps"},
    {"start": 15.6, "end": 20.0, "kind": "usecase"},
]
OUTRO = [{"start": 0.0, "end": 6.0, "kind": "outro"}]

PAGE = """<!doctype html><html class="dark" data-theme="dark"><head><meta charset="utf-8">
<link rel="stylesheet" href="{css}">
<style>
  html, body {{ margin: 0; width: {w}px; height: {h}px; overflow: hidden; background: #07060d; }}
  body {{ font-family: Inter, system-ui, sans-serif; color: #f5f3ff; }}
  #bg {{ position: absolute; inset: -40px; background: {bg}; background-size: cover; background-position: center;
        filter: saturate(1.1); }}
  #shade {{ position: absolute; inset: 0;
        background: radial-gradient(ellipse at center, rgba(7,6,13,0.35) 0%, rgba(7,6,13,0.82) 70%, #07060d 100%); }}
  .scene {{ position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center;
        justify-content: center; gap: 28px; text-align: center; opacity: 0; }}
  .eyebrow {{ font-size: 28px; font-weight: 600; letter-spacing: .18em; text-transform: uppercase; color: #c4b5fd; }}
  .big {{ font-size: 92px; font-weight: 700; line-height: 1.05; letter-spacing: -0.02em; max-width: 1500px; }}
  .mid {{ font-size: 40px; font-weight: 500; color: #ddd6fe; max-width: 1300px; line-height: 1.3; }}
  .logo {{ display: flex; align-items: center; gap: 28px; }}
  .mark {{ width: 120px; height: 120px; border-radius: 30px; background: linear-gradient(135deg, #a855f7, #6d28d9);
        display: grid; place-items: center; box-shadow: 0 20px 80px rgba(139, 92, 246, .55); }}
  .mark svg {{ width: 64px; height: 64px; }}
  .steps {{ display: flex; gap: 36px; }}
  .step {{ width: 470px; padding: 34px 36px; border-radius: 26px; background: rgba(24, 20, 40, .82);
        border: 1px solid rgba(167, 139, 250, .45); text-align: left; opacity: 0; }}
  .step .n {{ font-size: 22px; font-weight: 700; color: #a78bfa; letter-spacing: .1em; }}
  .step .h {{ font-size: 44px; font-weight: 700; margin-top: 12px; }}
  .step .p {{ font-size: 26px; color: #ddd6fe; margin-top: 12px; line-height: 1.35; }}
  .chips {{ display: flex; gap: 22px; }}
  .chip {{ padding: 14px 28px; border-radius: 999px; font-size: 30px; font-weight: 600;
        background: rgba(124, 58, 237, .22); border: 1px solid rgba(167, 139, 250, .6); opacity: 0; }}
  .badges {{ display: flex; gap: 22px; }}
  .badge {{ padding: 16px 30px; border-radius: 999px; font-size: 36px; font-weight: 700; opacity: 0; }}
</style></head><body>
<div id="bg"></div><div id="shade"></div>
<div class="scene" id="hook">
  <div class="eyebrow">Conformance testing</div>
  <div class="big">Does every packet follow the requirement?</div>
</div>
<div class="scene" id="brand">
  <div class="logo"><div class="mark"><svg viewBox="0 0 24 24" fill="none" stroke="white" stroke-width="2"
    stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l1.9 5.6L19.5 10l-5.6 1.9L12 17.5l-1.9-5.6L4.5 10
    l5.6-1.4z"/><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/></svg></div>
    <div class="big" style="font-size:120px">Janett AI</div></div>
  <div class="mid">Checks DIS and IPv6 network captures against a set of requirements.</div>
</div>
<div class="scene" id="steps">
  <div class="eyebrow">One capture, two ways</div>
  <div class="steps">
    <div class="step" data-i="0"><div class="n">STEP 1</div><div class="h">Manual review</div>
      <div class="p">A tester marks each packet Pass or Fail, with a reason.</div></div>
    <div class="step" data-i="1"><div class="n">STEP 2</div><div class="h">AI Enabler</div>
      <div class="p">A local model proposes rules. Code trial-runs them.</div></div>
    <div class="step" data-i="2"><div class="n">STEP 3</div><div class="h">Compare</div>
      <div class="p">Both results, side by side, against the planted faults.</div></div>
  </div>
</div>
<div class="scene" id="usecase">
  <div class="eyebrow" style="text-transform:none;letter-spacing:.08em">{protocol} · {requirement}</div>
  <div class="big">{title}</div>
  <div class="chips">{chips}</div>
</div>
<div class="scene" id="outro">
  <div class="badges">
    <div class="badge" data-i="0" style="background:rgba(139,92,246,.25);border:1px solid #a78bfa">AI proposes</div>
    <div class="badge" data-i="1" style="background:rgba(14,165,233,.22);border:1px solid #7dd3fc">Code decides</div>
    <div class="badge" data-i="2" style="background:rgba(245,158,11,.22);border:1px solid #fcd34d">You approve</div>
  </div>
  <div class="big" style="font-size:110px">Janett AI</div>
  <div class="mid">Runs on your own machine, with a local model.</div>
</div>
<script>
  const scenes = {scenes};
  const ease = (x) => 1 - Math.pow(1 - Math.min(Math.max(x, 0), 1), 3);
  window.render = (t) => {{
    document.getElementById('bg').style.transform = `scale(${{1.04 + t * 0.003}})`;
    for (const s of scenes) {{
      const el = document.getElementById(s.kind);
      const local = t - s.start, length = s.end - s.start;
      const fadeIn = ease(local / 0.6), fadeOut = ease((s.end - t) / 0.5);
      const visible = local >= 0 && t < s.end;
      el.style.opacity = visible ? Math.min(fadeIn, fadeOut) : 0;
      el.style.transform = `translateY(${{(1 - fadeIn) * 30}}px)`;
      el.querySelectorAll('[data-i], .chip').forEach((item, i) => {{
        const k = ease((local - 0.5 - i * 0.45) / 0.5);
        item.style.opacity = visible ? Math.min(k, fadeOut) : 0;
        item.style.transform = `translateY(${{(1 - k) * 24}}px)`;
      }});
    }}
  }};
</script></body></html>"""


def _background(path: Path | None) -> str:
    if path is None:
        return "radial-gradient(circle at 30% 30%, #4c1d95 0%, #1e1b4b 40%, #07060d 80%)"
    data = base64.b64encode(path.read_bytes()).decode()
    return f"url(data:image/png;base64,{data})"


def render(card: dict, scenes: list[dict], css: str, background: Path | None, out: Path, chromium: str | None) -> None:
    chips = "".join(f'<div class="chip">{fact}</div>' for fact in card["facts"])
    html = PAGE.format(
        css=css, w=WIDTH, h=HEIGHT, bg=_background(background), chips=chips, scenes=json.dumps(scenes), **card
    )
    seconds = scenes[-1]["end"]
    ffmpeg = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS), "-i", "-"]
        + ["-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", str(out)],
        stdin=subprocess.PIPE,
    )
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chromium) if chromium else p.chromium.launch()
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})
        # Load the page from the UI's origin, so the stylesheet's fonts load without a cross-origin request.
        page.goto(css, wait_until="load")
        page.set_content(html, wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        for frame in range(int(seconds * FPS)):
            page.evaluate("t => window.render(t)", frame / FPS)
            ffmpeg.stdin.write(page.screenshot(type="png"))
        browser.close()
    ffmpeg.stdin.close()
    if ffmpeg.wait() != 0:
        raise RuntimeError(f"ffmpeg couldn't write {out}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("requirement", choices=sorted(CARDS))
    parser.add_argument("--out", type=Path, required=True, help="The folder for intro.mp4 and outro.mp4.")
    parser.add_argument("--url", default="http://127.0.0.1:18050", help="The demo stack's UI, for the stylesheet.")
    parser.add_argument("--background", type=Path)
    parser.add_argument("--chromium")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    css = f"{args.url}/assets/janett.css"
    card = CARDS[args.requirement]
    render(card, INTRO, css, args.background, args.out / "intro.mp4", args.chromium)
    render(card, OUTRO, css, args.background, args.out / "outro.mp4", args.chromium)


if __name__ == "__main__":
    main()
