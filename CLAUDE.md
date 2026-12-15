# janett-ai

A rewrite of Janett AI as a separate product: a Python application built with Dash.

## Conventions

- Conventional commits: `feat:` `fix:` `chore:` `docs:` `test:`.
- Run the design round before building, and record its decisions in
  `docs/design.md`.

## Architecture

The architecture lives in `docs/architecture/`: one `.md` per diagram
holding a Mermaid block (the source of truth), with a generated
`.excalidraw` and `.png` beside it and an `index.md` that lists them.
Use the `architecture-diagrams` skill to draw or update them. After any
change to the Mermaid, render again:

```bash
node ~/repos/agentic-os/tools/diagram/diagram.mjs render docs/architecture
```

Never edit the `.excalidraw` or `.png` files by hand. When a change alters
the system's shape (a new service, store, or outside dependency), update
the diagrams in the same commit.

## Commands

```bash
uv sync              # Install dependencies into .venv
uv run pytest        # Run the tests (excludes live tests)
uv run pytest -m live -s  # Run the live Ollama test (needs ornith-1.5:9b)
uv run pytest -m e2e      # Run the browser tests (needs the front-end build and Chromium)
uv run ruff check    # Lint
uv run ruff format   # Format
```

## Front end

The `janett_ui` Dash components (Magic UI, React 18, TypeScript) and the
Tailwind CSS live in `frontend/`. Build them before running the UI or the
tests; the output is gitignored, and the Docker build runs the same steps.

```bash
npm --prefix frontend ci         # Install the locked npm packages
npm --prefix frontend run build  # Write src/janett_ui/ and src/janett_ai/ui/assets/janett.css
```

The browser tests in `tests/e2e/` start the API and the Dash dev server in
threads, with a temporary database and the scripted demo model
(`janett_ai.testing.ScriptedChat`). They fail on any console error or warning
and on any Dash callback error. They launch Playwright's own Chromium when
it's installed (`uv run playwright install chromium`). Otherwise they use the
executable at `JANETT_CHROMIUM`, and they fail with a message that says so
when neither exists. The DGX lacks the Chromium that this Playwright version
pins, so set `JANETT_CHROMIUM` to the one under `~/.cache/ms-playwright/`:

```bash
JANETT_CHROMIUM=~/.cache/ms-playwright/chromium-1254/chrome-linux-arm64/chrome uv run pytest -m e2e
```

Outside Docker, Ollama is on `localhost`: set
`JANETT_OLLAMA_URL=http://localhost:11434/v1` and
`JANETT_OLLAMA_HOST=http://localhost:11434`.

Magic UI source sits in `frontend/src/magicui/`. Add an item with
`npx shadcn@latest add "https://magicui.design/r/<name>.json"` from
`frontend/`. Never edit `src/janett_ui/`; it's generated.

## Skills

Built-in agent skills live in `src/janett_ai/skills/<name>/SKILL.md`. The
store seeds a built-in skill only when no version of it exists, so editing a
`SKILL.md` doesn't change an existing database.

## Docker

```bash
scripts/install.sh [--tier small]    # Install Docker, Ollama, and models; write .env; start (install.ps1 on Windows)
cp .env.example .env                 # Then set JANETT_API_KEY
docker compose up -d --build --wait  # Build and start api and ui
docker compose logs -f api           # Follow the API log
docker compose exec api python -c "..."  # Call the API (port 8000 isn't published)
docker compose down -v               # Stop and delete the data volume
```

A second stack on the same host needs its own project, port, and image name,
so its build never retags the live stack's image:

```bash
JANETT_IMAGE=janett-ai-test:latest JANETT_UI_PORT=18050 docker compose -p janett-ai-test up -d --build --wait
```

Never put the licensed standards in the repo or the image. `standards/` stays
in `.gitignore` and `.dockerignore`.
