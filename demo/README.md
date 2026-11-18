# Demo videos

These scripts record and edit the two demo videos: DIS (UC1.1, protocol version
consistency) and IPv6 (IP6.4, payload length matches the payload). Each video
shows the manual review, then the AI Enabler on the same capture, then the
comparison.

Everything they write goes to `demo/output/`, which git ignores. The DIS video
shows text from the licensed standard, so keep it internal: don't commit it,
publish it, or share it outside the team.

## Before you start

- The live stack and the GPU gate are running, with `ornith-1.5:35b-32k` and
  `ornith-1.5:9b` calibrated.
- The front end is built: `npm --prefix frontend ci && npm --prefix frontend run build`.
- `.env` sets `JANETT_STANDARDS_DIR` and `JANETT_SPEC_PDF`, so the DIS standard
  is mounted.
- Chromium: set `--chromium` to
  `~/.cache/ms-playwright/chromium-1254/chrome-linux-arm64/chrome` on the DGX.

## Make a video

1. Reset the demo stack. It runs as the Compose project `janett-ai-demo` on
   `127.0.0.1:18050`, with its own volumes, so the live stack isn't touched:

   ```bash
   demo/reset.sh
   ```

2. Record a take. The real model runs, so a take lasts 4–6 minutes, and its
   result can vary. Keep a take whose run finds the planted faults:

   ```bash
   uv run python demo/record.py UC1.1 --out demo/output/uc1.1/take1 --chromium "$CHROMIUM"
   ```

   The take folder holds `raw.webm` and `marks.json`, the times of each scene
   and of the wait for the model.

3. Render the intro and end cards. `--background` is optional art for the
   cards, such as a Flux image from ComfyUI:

   ```bash
   uv run python demo/cards.py UC1.1 --out demo/output/uc1.1 --background demo/output/background.png --chromium "$CHROMIUM"
   ```

4. Make the music once. It's synthesized, so it has no license to track:

   ```bash
   uv run python demo/music.py demo/output/music.wav
   ```

5. Edit. The wait for the model plays at 4× speed, under the "4× speed" label
   that the recording shows:

   ```bash
   uv run python demo/edit.py demo/output/uc1.1/take1 --intro demo/output/uc1.1/intro.mp4 \
       --outro demo/output/uc1.1/outro.mp4 --music demo/output/music.wav --out demo/output/uc1.1/demo.mp4
   ```

Use `IP6.4` and `demo/output/ip6.4/` for the IPv6 video. Reset the demo stack
before each final take, so the page shows no earlier runs.

## Background art

ComfyUI runs behind the agentic-os GPU gate, which refuses small models while a
ComfyUI job runs. Generate art before or after recording, never during. Queue a
Flux job from `~/repos/agentic-os`:

```bash
~/.deno/bin/deno run --env-file=.env --allow-all spine/studio.ts submit --project=janett-demo \
    --template=flux-txt2img --params='{"prompt": "...", "width": 1536, "height": 864}' --caller=janett-demo
```
