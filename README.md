# Janett AI

Janett AI checks DIS network captures against a set of use cases. It runs as
two services from one image: a FastAPI `api` and a Dash `ui`.

See [CLAUDE.md](CLAUDE.md) for conventions and commands.

## Prerequisites

- Docker with Compose v2 or later.
- A local Ollama server with `ornith-1.5:35b`, or an Anthropic API key, to
  draft rules, explain results, and run the AI analysis. The rest of the
  workbench runs without one.

## Run it

1. Copy the example environment file:

   ```bash
   cp .env.example .env
   ```

2. Set `JANETT_API_KEY` in `.env` to a long random string. The API refuses to
   start without it. Optionally set `ANTHROPIC_API_KEY` to add
   Claude. See [Models](#models).
3. Start the services:

   ```bash
   docker compose up -d --wait
   ```

4. Open `http://localhost:8050`. Change the port with `JANETT_UI_PORT`.

   The UI has no login, so it listens on `127.0.0.1` only. To reach it from
   another machine, set `JANETT_UI_BIND` to a private address, such as the
   host's Tailscale IP. Anyone who can reach that address can use the app.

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

## Two modes

The workbench checks a capture in two ways, so you can compare a person's
review with the agent's.

1. On the **Captures** tab, select faults, and then click **Generate
   capture**. The planted faults are the ground truth.
2. On the **Manual review** tab, choose the use case first, then the
   capture, and then click **Start review**. The packet table shows the
   fields that matter for the use case; turn on **Show all fields** to see
   the rest. Click the rows that you think break the use case, and then
   click **Flag selected**. When you're done, click **Submit review**.
3. On the **AI analysis** tab, choose the capture, a requirement, and a
   model, and then click **Run agent**. The default model is
   `ornith-1.5:35b`. The agent follows a managed skill, trial-runs rules
   against the capture, and records each step.
4. On **AI analysis**, click **Review** and then **Approve** on each rule
   that the agent proposed, so that it runs in later checks.
5. On the **Compare** tab, click **Run approved rules** to fill the third
   column. The table shows the manual review, the agent's findings, and the
   approved rules side by side, each scored against the planted faults.

The **Rules** tab shows each rule as a plain-language sentence, such as
"Declared length (bytes) must equal Captured length (bytes).", grouped by use
case. Filter by use case and status, or search by ID, title, or sentence.
Click **Show JSON** to see the rule as the API stores it.

To stop an approved rule from running, click **Retire** on it in the
**Rules** tab. Retiring is final. To bring the rule back, edit it and
approve the new version. The API edits rules through `PUT /rules/{id}/{version}`.

## Models

The default model is Ornith, which runs on a local Ollama server. Pull it on
the host before you start the services:

```bash
ollama pull ornith-1.5:35b
```

The `api` container reaches Ollama through two variables:

- `JANETT_OLLAMA_HOST` is the address of Ollama's native API, which the agent
  uses. It defaults to `http://host.docker.internal:11434`.
- `JANETT_OLLAMA_URL` is Ollama's OpenAI-compatible `/v1` endpoint, which
  drafting and explanations use. It defaults to
  `http://host.docker.internal:11434/v1`.

`JANETT_LLM_MODEL` sets the model for drafting and explanations. You choose
the agent's model on the **AI analysis** tab.

Claude is optional. Set `ANTHROPIC_API_KEY` in `.env` to show Claude in the
model list.

## Skills

The agent follows skills, which ship in `src/janett_ai/skills/`. The API seeds
a built-in skill only when no version of that skill exists, so an existing
database keeps its versions. To pick up updated built-in skills, do one of
the following:

- Delete the data volume with `docker compose down -v`. This deletes all
  captures, reviews, and rules.
- On the **Skills** tab, paste the new text and save it as a new version.
