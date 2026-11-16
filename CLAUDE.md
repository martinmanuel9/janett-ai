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

Magic UI source sits in `frontend/src/magicui/`. Add an item with
`npx shadcn@latest add "https://magicui.design/r/<name>.json"` from
`frontend/`. Never edit `src/janett_ui/`; it's generated.

## Skills

Built-in agent skills live in `src/janett_ai/skills/<name>/SKILL.md`. The
store seeds a built-in skill only when no version of it exists, so editing a
`SKILL.md` doesn't change an existing database.

## Docker

```bash
cp .env.example .env                 # Then set JANETT_API_KEY
docker compose up -d --build --wait  # Build and start api and ui
docker compose logs -f api           # Follow the API log
docker compose exec api python -c "..."  # Call the API (port 8000 isn't published)
docker compose down -v               # Stop and delete the data volume
```

Never put the licensed standards in the repo or the image. `standards/` stays
in `.gitignore` and `.dockerignore`.
