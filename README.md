# janett-ai

A workbench that checks DIS network captures for conformance. It runs as two
services from one image: a FastAPI `api` and a Dash `ui`.

See [CLAUDE.md](CLAUDE.md) for conventions and commands.

## Prerequisites

- Docker with Compose v2 or later.
- An Anthropic API key, or a local Ollama server, to draft and explain rules.
  The rest of the workbench runs without one.

## Run it

1. Copy the example environment file:

   ```bash
   cp .env.example .env
   ```

2. Set `JANETT_API_KEY` in `.env` to a long random string. The API refuses to
   start without it. Set `ANTHROPIC_API_KEY`, or set `JANETT_LLM=ollama` and
   `JANETT_LLM_MODEL`.
3. Start the services:

   ```bash
   docker compose up -d --wait
   ```

4. Open `http://localhost:8050`. Change the port with `JANETT_UI_PORT`.

The API doesn't publish a port. The UI reaches it at `http://api:8000` on the
Compose network. The `janett-data` volume holds the SQLite database. Stop the
services with `docker compose down`. Add `-v` to delete the data.

## Choose the DIS ports

The workbench treats a UDP datagram as DIS when its source port or destination
port is in `JANETT_DIS_PORTS`, a comma-separated list that defaults to `3000`.
It counts other datagrams, such as mDNS or NTP, as `non_dis` and leaves them
out of runs. The capture upload response reports `non_dis` beside
`skipped_frames`. If your exercise uses other ports, set the variable in
`.env`, for example `JANETT_DIS_PORTS=3000,3001`. Otherwise, a run checks no
records.

## Mount the licensed standard

The standard is licensed, so the repository and the image never contain it.

1. Put the PDF in a directory on the host, for example `./standards/12781_2012.pdf`.
   The `standards/` directory is in `.gitignore` and `.dockerignore`.
2. In `.env`, set `JANETT_STANDARDS_DIR` to that directory and
   `JANETT_SPEC_PDF=/standards/12781_2012.pdf`.
3. Restart with `docker compose up -d --wait`.

Check that `GET /health` reports `spec_indexed: true`. Without the standard,
the workbench still works, and AI drafting cites only the requirement text.

## Demo

1. Generate a capture with all faults and run it.
2. Look at the score. Each planted fault shows as detected, except UC1.5,
   which has no approved rule yet.
3. Draft a rule for UC1.5 with AI, approve it, and run again.
4. Explain a failure.
