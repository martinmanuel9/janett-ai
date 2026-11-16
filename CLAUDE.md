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
uv run pytest        # Run the tests
uv run ruff check    # Lint
uv run ruff format   # Format
```
