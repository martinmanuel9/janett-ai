# Janett AI

Janett AI checks DIS and IPv6 network captures against a set of requirements (use cases).
It runs as three services: a FastAPI `api` and a Dash `ui`, which share one image,
and a Postgres `db`.

See [CLAUDE.md](CLAUDE.md) for conventions and commands.

## Install

Janett AI runs on Linux, macOS, and Windows. The app runs in Docker, and the
models run in Ollama, natively on the same machine, so they can use its GPU.
Everything stays on your machine: no cloud service is needed.

### Quick install

One script installs what's missing, downloads the models, and starts the app.
It asks before it installs anything. You don't need to know Docker or Ollama.

1. Get access. The repository is private, so ask its owner to add your GitHub
   account.
2. Install Git, if you don't have it:

   | Platform | How |
   | --- | --- |
   | Windows | In PowerShell, run `winget install --id Git.Git -e`, and then open a new PowerShell window. |
   | macOS | In Terminal, run `git --version`, and accept the offer to install the developer tools. |
   | Ubuntu, Debian | Run `sudo apt-get install git`. |

3. Sign in to GitHub. On Windows, Git opens a browser window when you clone.
   On macOS and Linux, install the [GitHub CLI](https://cli.github.com) and
   run `gh auth login`.
4. Get the code:

   ```bash
   git clone https://github.com/martinmanuel9/janett-ai.git
   cd janett-ai
   ```

5. Run the install script.

   On macOS and Linux:

   ```bash
   scripts/install.sh
   ```

   On Windows, in PowerShell:

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\install.ps1
   ```

6. When the script finishes, open the address that it prints, which is
   `http://localhost:8050` unless you change it.

The script stops for you in these cases:

- **Windows, the first time:** if WSL 2 is off, the script turns it on and
  asks you to restart Windows. Run the script again afterward.
- **Windows and macOS:** Docker Desktop opens and asks you to accept its terms.
  You can skip signing in. Docker Desktop needs a
  [paid plan](https://docs.docker.com/subscription/desktop-license/) at larger
  companies and government agencies.
- **Linux:** the script asks before it adds you to the `docker` group, whose
  members can control the whole machine, and before it makes Ollama listen on
  the Docker bridge instead of `localhost`.

If anything stops it, such as a lost connection, run the script again. It
keeps what's done.

| Option | Windows | What it does |
| --- | --- | --- |
| `--tier full`, `small`, or `demo` | `-Tier` | Chooses the models. Without it, the script suggests a tier from the machine's memory. Run it again with another tier to switch. |
| `--yes` | `-Yes` | Accepts every question that the script asks. |
| `--no-start` | `-NoStart` | Sets everything up, but doesn't start the app. |

The script installs software on Windows, macOS 14 or later, Ubuntu, and
Debian. On another Linux distribution,
[install the tools by hand](#1-install-the-tools-by-hand), and the script does
the rest.

### Requirements

Choose a tier by the memory that the models can use: RAM and VRAM on Linux and
Windows, or unified memory on a Mac with Apple silicon.

| Tier | Memory | Models | Download |
| --- | --- | --- | --- |
| Full | 48 GB or more | `ornith-1.5:35b`, its 32K-context variant, `ornith-1.5:9b`, and `bge-m3` | About 30 GB |
| Small | 16 GB | `ornith-1.5:9b` and `bge-m3` | About 8 GB |
| Demo | 8 GB | None. It replays a fixed analysis. | None |

In the full tier, Ornith 35B runs the AI Enabler, and Ornith 9B observes the
run and checks the observer's work. Both stay loaded at once, which with the
32K context needs about 40 GB. A Mac lets its GPU use only part of its unified
memory, so a Mac needs 48 GB too.

In the small tier, Ornith 9B runs the AI Enabler and observes it. Checking the
observer's work then needs a model from another family, `qwen3.6` (23 GB), so
each observer card says **Policy check unavailable**. Verdicts, findings, and
scores don't depend on it.

The install script suggests a tier from RAM alone. If a large GPU lets your
machine run a bigger tier, choose it with `--tier`.

You also need the following, which the script installs, except Git:

- Git, to clone the repository.
- Docker with Compose v2: Docker Engine and the Compose plugin on Linux, or
  Docker Desktop on macOS and Windows. Windows uses the WSL 2 backend.
- Ollama 0.34 or later.
- About 5 GB of disk for the Docker images, besides the models.

## Install by hand

These steps do what the script does. After a quick install, skip to
[Check the install](#6-check-the-install).

### 1. Install the tools by hand

#### Linux

1. Install Docker Engine and the Compose plugin for your distribution, as
   [Install Docker Engine](https://docs.docker.com/engine/install/) describes.
   To run `docker` without `sudo`, add yourself to the `docker` group and sign
   in again.
2. Install Ollama:

   ```bash
   curl -fsSL https://ollama.com/install.sh | sh
   ```

3. Let the containers reach Ollama. Ollama listens on `127.0.0.1` by default,
   which containers can't reach. Make it listen on the Docker bridge instead:

   ```bash
   sudo systemctl edit ollama
   ```

   Add these lines, save, and restart Ollama:

   ```ini
   [Unit]
   After=docker.service
   Wants=docker.service

   [Service]
   Environment="OLLAMA_HOST=172.17.0.1:11434"
   ```

   ```bash
   sudo systemctl restart ollama
   ```

   If `docker network inspect bridge -f '{{(index .IPAM.Config 0).Gateway}}'`
   prints an address other than `172.17.0.1`, use that address instead. Avoid
   `0.0.0.0`, which exposes Ollama to your whole network.

   Ollama has no password. Without a firewall, another computer on your local
   network could route to the bridge address and use Ollama, so block port
   11434 on networks you don't trust.
4. Point the `ollama` command at the same address. Add this line to
   `~/.bashrc` or `~/.zshrc`, then open a new terminal:

   ```bash
   export OLLAMA_HOST=172.17.0.1:11434
   ```

#### macOS

1. Install [Docker Desktop for Mac](https://docs.docker.com/desktop/setup/install/mac-install/)
   and start it.
2. Install [Ollama for macOS](https://ollama.com/download/mac), move it to
   **Applications**, and start it. It runs from the menu bar.

Docker Desktop reaches Ollama on the Mac through `host.docker.internal`, so no
other setup is needed. Docker on a Mac can't use the GPU, which is why Ollama
runs natively.

#### Windows

Run these in PowerShell:

```powershell
winget install --id Git.Git -e
winget install --id Docker.DockerDesktop -e
winget install --id Ollama.Ollama -e
```

Start Docker Desktop, and accept its offer to turn on WSL 2 if it asks.
Restart Windows if the installer says to. Ollama starts on its own and runs
from the system tray. Docker Desktop reaches it through
`host.docker.internal`, so no other setup is needed.

### 2. Get the code

```bash
git clone https://github.com/martinmanuel9/janett-ai.git
cd janett-ai
```

The repository is private, so Git asks you to sign in to a GitHub account that
has access. On Windows, Git opens a browser window for this. On Linux and
macOS, install the [GitHub CLI](https://cli.github.com) and run
`gh auth login` first.

Run every later command from this folder.

### 3. Download the models

Check that Ollama answers, then pull the models for your tier. Run these in a
terminal, or in PowerShell on Windows.

```bash
ollama list
```

Full tier:

```bash
ollama pull ornith-1.5:35b
ollama pull ornith-1.5:9b
ollama pull bge-m3
```

Then build the 32K-context variant, which the AI Enabler uses by default.
Ornith 35B's own window is 8,192 tokens, which cuts off long runs. On Linux
and macOS:

```bash
printf 'FROM ornith-1.5:35b\nPARAMETER num_ctx 32768\n' > Modelfile.32k
ollama create ornith-1.5:35b-32k -f Modelfile.32k
rm Modelfile.32k
```

On Windows:

```powershell
"FROM ornith-1.5:35b`nPARAMETER num_ctx 32768" | Set-Content Modelfile.32k
ollama create ornith-1.5:35b-32k -f Modelfile.32k
Remove-Item Modelfile.32k
```

Small tier:

```bash
ollama pull ornith-1.5:9b
ollama pull bge-m3
```

### 4. Configure

1. Copy the example environment file. On Windows, use
   `Copy-Item .env.example .env`.

   ```bash
   cp .env.example .env
   ```

2. Set `JANETT_API_KEY` and `JANETT_DB_PASSWORD` in `.env` to long random
   strings. Compose and the API refuse to start without them. Set the
   database password before the first start: the database keeps the password
   it was created with. To make a string on Linux and macOS, run
   `openssl rand -hex 32`. On Windows, run
   `-join ((1..32) | ForEach-Object { '{0:x2}' -f (Get-Random -Maximum 256) })`.
3. In the small tier, set `JANETT_LLM_MODEL=ornith-1.5:9b`, the model for
   drafting and explaining rules.

Optionally set `ANTHROPIC_API_KEY` to add Claude. See [Models](#models).

### 5. Start

```bash
docker compose up -d --build --wait
```

The first start builds the image, which takes a few minutes. Open
`http://localhost:8050`. Change the port with `JANETT_UI_PORT`.

The UI has no login, so it listens on `127.0.0.1` only. To reach it from
another machine, set `JANETT_UI_BIND` to a private address, such as the host's
Tailscale IP. Anyone who can reach that address can use the app.

The API and the database don't publish a port. The UI reaches the API at
`http://api:8000` on the Compose network, and the API reaches Postgres at
`db:5432`. The `janett-db` volume holds the database. The API starts after the
database passes its health check, applies the database migrations, and then
reports healthy.

### 6. Check the install

1. Check that all three services report healthy:

   ```bash
   docker compose ps
   ```

2. Check that the API reaches Ollama. It prints the models that Ollama has:

   ```bash
   docker compose exec api python -c "import os, urllib.request as u; print(u.urlopen(os.environ['JANETT_OLLAMA_HOST'] + '/api/tags').read()[:300])"
   ```

3. Open `http://localhost:8050`. On **Home**, find UC1.1 and select
   **Try it**. Choose **AI**, select **Next**, and then select **Run agent**.
   In the small tier, choose **Ornith 1.5 9B (local)** before you run it. The
   first run loads the model, so it takes longer.

To check the app without a model, set `JANETT_SCRIPTED_MODEL=1` in `.env` and
run `docker compose up -d --wait` again. The model list then offers
**Scripted demo (no model)**, which replays a fixed analysis.

### 7. Update or uninstall

To update, pull the code and rebuild:

```bash
git pull
docker compose up -d --build --wait
```

Stop the services with `docker compose down`. Add `-v` to delete the data,
including the SQLite backup on `janett-data`. To free the models' disk space,
run `ollama rm` for each model that you pulled.

### Optional: the licensed DIS standard

DIS search and the standard requirements need material that isn't in the
repository: the licensed DIS standard, and dis-janett's database. The app
installs and runs without them. Without the standard, DIS search says the
standard isn't mounted. To add them, see
[Mount the licensed standard](#mount-the-licensed-standard) and
[Import the standard requirements](#import-the-standard-requirements). On
Windows, run `scripts/import-standard-requirements.sh` from WSL.

## Run it with Docker

The [Install](#install) steps start the stack with Docker Compose. This
section covers the optional services.

### Browse the database with Studio

Supabase Studio is optional. Start it with the `studio` profile:

```bash
docker compose --profile studio up -d
```

Open `http://127.0.0.1:55443`. Change the port with `JANETT_STUDIO_PORT`.
Studio has no login and can edit any row, so it listens on `127.0.0.1` only.

## Moving from SQLite

Before slice 6, Janett AI kept its data in a SQLite file on the `janett-data`
volume. The upgrade copies that data into a new, empty Postgres database on the
`janett-db` volume. The copy refuses a database that already holds data, and
the new API seeds requirements, rules, and skills the first time it starts. So
build the new image first, and run the copy before the new API ever starts.

The commands name the Compose project, `janett-ai`, with `-p`. For a stack with
another project name, use that name in every command, including the volume name
in the recovery step.

1. Add a database password to `.env`. Use a long random string:

   ```bash
   echo "JANETT_DB_PASSWORD=$(openssl rand -hex 32)" >> .env
   ```

   The database keeps the password it was created with, so set it now.
2. Get the new code, and build the new image. Don't run `docker compose up`
   yet:

   ```bash
   git pull
   docker compose -p janett-ai build api
   ```

   The `ui` service uses the same image, so this builds both.
3. Stop the old API and UI, so nothing writes to the SQLite file while you copy
   it:

   ```bash
   docker compose -p janett-ai stop ui api
   ```

4. Start only the database:

   ```bash
   docker compose -p janett-ai up -d --wait db
   ```

5. Run the copy in a one-off `api` container. `--no-deps` keeps Compose from
   starting the API:

   ```bash
   docker compose -p janett-ai run --rm --no-deps api janett migrate-sqlite
   ```

   The command reads `/data/janett.db` on the `janett-data` volume. Set
   `JANETT_SQLITE_PATH` or pass `--from PATH` to read another file. It keeps
   IDs and prints the row counts of the source and the copy for each table.
   Check that each pair matches. It doesn't copy the spec index, which the
   API rebuilds.
6. Start everything on the new image:

   ```bash
   docker compose -p janett-ai up -d --wait
   ```

7. Optionally, [import the standard requirements](#import-the-standard-requirements).

The SQLite file stays on the `janett-data` volume as a backup. Delete it when
you no longer need it.

### If the copy says the target database isn't empty

The new API started on the new database before the copy, and seeded it. No
data is lost: the SQLite file is still on `janett-data`. Stop the stack,
remove only the new database's volume, and start again from step 4:

```bash
docker compose -p janett-ai down
docker volume rm janett-ai_janett-db
```

Never remove the `janett-ai_janett-data` volume, which holds the SQLite file,
and never add `-v` to `docker compose down`, which removes both volumes.

## Import the standard requirements

The standard requirements are dis-janett's requirements from the DIS
standard. The **RAG Knowledge** page lists them, and DIS checks and DIS agent
runs use them as reference material. To import them, start the stack, so that
the `api` service is running, and run this from the repository root on the
host:

```bash
scripts/import-standard-requirements.sh
```

The script reads dis-janett's database container, `dis-janett-db-1`, and
writes into the `janett-ai` Compose project. Set either with a flag:

- `-p PROJECT`: the janett-ai Compose project to import into.
- `-s CONTAINER`: the dis-janett database container to read from.

Running it again updates rows by ID and revision. The requirement texts are
licensed, so the script pipes them from one container to the other. They stay
only in janett-ai's database: they never touch other files on disk, git, the
image, or the logs. The API embeds them in the background.

## Run it without Docker

To work on the code, run the API and the UI on the host. Postgres still runs
in Docker, and Ollama runs as in [Install the tools by hand](#1-install-the-tools-by-hand).

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/), Git,
   and Node.js 22. uv installs the Python version that the project pins.

   | Platform | Commands |
   | --- | --- |
   | Linux | `curl -LsSf https://astral.sh/uv/install.sh \| sh`, then install [Node.js 22](https://nodejs.org/en/download) |
   | macOS, with [Homebrew](https://brew.sh) | `brew install uv git node@22`, then `brew link --overwrite node@22` |
   | Windows | `winget install --id astral-sh.uv -e`, then install [Node.js 22](https://nodejs.org/en/download) |

   Open a new terminal afterward, so it finds the new commands.
2. Install the Python and npm packages, and build the front end. These
   commands are the same on every platform. If PowerShell refuses to run
   `npm`, use `npm.cmd` instead:

   ```bash
   uv sync
   npm --prefix frontend ci
   npm --prefix frontend run build
   ```

   The build writes the generated `src/janett_ui/` package and
   `src/janett_ai/ui/assets/janett.css`, which Git ignores.
3. Start a Postgres database that has pgvector, such as the one Compose runs.
   The Compose database publishes no port, so run a separate one and publish
   its port on loopback:

   ```bash
   docker run -d --name janett-dev-db -p 127.0.0.1:55432:5432 -e POSTGRES_PASSWORD=dev-password supabase/postgres:17.11.0.006
   ```

   The API applies its migrations at startup.
4. Start the API. The Ollama variables default to `host.docker.internal`,
   which is for containers, so point both at Ollama's own address.

   On Linux and macOS:

   ```bash
   export JANETT_API_KEY=dev-key JANETT_DB_PASSWORD=dev-password
   export JANETT_DB_HOST=127.0.0.1 JANETT_DB_PORT=55432
   export JANETT_OLLAMA_URL=http://localhost:11434/v1
   export JANETT_OLLAMA_HOST=http://localhost:11434
   uv run uvicorn janett_ai.api.main:app --port 8000
   ```

   On Linux, if you made Ollama listen on the Docker bridge, use
   `172.17.0.1` instead of `localhost` in both Ollama variables.

   On Windows, in PowerShell:

   ```powershell
   $env:JANETT_API_KEY = "dev-key"
   $env:JANETT_DB_PASSWORD = "dev-password"
   $env:JANETT_DB_HOST = "127.0.0.1"
   $env:JANETT_DB_PORT = "55432"
   $env:JANETT_OLLAMA_URL = "http://localhost:11434/v1"
   $env:JANETT_OLLAMA_HOST = "http://localhost:11434"
   uv run uvicorn janett_ai.api.main:app --port 8000
   ```

5. In another terminal, start the UI.

   On Linux and macOS:

   ```bash
   export JANETT_API_URL=http://localhost:8000 JANETT_API_KEY=dev-key
   uv run python -m janett_ai.ui.wsgi
   ```

   On Windows, in PowerShell:

   ```powershell
   $env:JANETT_API_URL = "http://localhost:8000"
   $env:JANETT_API_KEY = "dev-key"
   uv run python -m janett_ai.ui.wsgi
   ```

   Open `http://localhost:8050`. The dev server listens on all interfaces, so
   run it only on a trusted network. If the Docker stack is running, stop it
   first with `docker compose down`, because it uses the same port.

To stop, press Ctrl+C in both terminals, and remove the database with
`docker rm -f -v janett-dev-db`. This deletes its data.

To try the app without a model, set `JANETT_SCRIPTED_MODEL` to `1` for the API.
The model list then offers **Scripted demo (no model)** as the default. It
replays a fixed analysis that finds the hello world's fault.

## Choose the DIS ports

Janett AI treats a UDP datagram as DIS when its source port or destination
port is in `JANETT_DIS_PORTS`, a comma-separated list that defaults to `3000`.
It counts other datagrams, such as mDNS or NTP, as `non_dis` and leaves them
out of runs. The capture upload response reports `non_dis` beside
`skipped_frames`. If your exercise uses other ports, set the variable in
`.env`, for example `JANETT_DIS_PORTS=3000,3001`. Otherwise, a run checks no
records.

## Mount the licensed standard

The standard is licensed, so the repository and the image never contain it.
Janett AI reads the PDF from the directory that `JANETT_STANDARDS_DIR` names,
mounted read-only into the `api` container.

1. Put the PDF in a directory on the host, for example `./standards/12781_2012.pdf`.
   The `standards/` directory is in `.gitignore` and `.dockerignore`.
2. In `.env`, set `JANETT_STANDARDS_DIR` to that directory and
   `JANETT_SPEC_PDF=/standards/12781_2012.pdf`.
3. Restart with `docker compose up -d --wait`.

Check that `GET /health` reports `spec_indexed: true`. Without the standard,
Janett AI still works, and AI drafting cites only the requirement text.

**Upgrade from slice 3.** The upgrade rebuilds the spec index so it can hold
both the DIS standard and the IPv6 RFCs, which clears the DIS pages. The RFCs
index again at startup, but the DIS standard indexes again only while the PDF
is mounted. Keep `JANETT_SPEC_PDF` set, or mount the PDF again, and restart.
Until then, `GET /health` reports `spec_indexed: false`.

## Check a capture

Janett AI checks a capture by hand, with the AI agent, or both, so you can
compare a person's review with the agent's. A hello world or a generated
capture has planted faults, which are the ground truth for the scores. An
uploaded capture has none, so its checks show findings without recall or
precision.

![The Home page, with a hello world card for each requirement](docs/screenshots/home.png)

### Start from a hello world

**Home** lists the requirements. Each card names the fields that the requirement
checks. A requirement with a hello world has a **Try it** button: it generates a
small capture with one planted fault for that requirement and opens the
**New check** wizard on it. **Recent activity** shows the latest agent runs,
captures, and skills.

### Follow the New check wizard

The wizard walks you through a whole check. Click **New check** in the
sidebar, or **Try it** on a hello world.

1. **Capture**: start from a hello world, or pick an existing capture.
2. **Requirement (use case)**: choose the requirement to check.
3. **Mode**: choose **Manual**, **AI**, or **Both**, and then click
   **Start**.
4. **Run**: a banner guides you through the pages that the mode needs.
   - On **Manual review**, click **Start review**, click a row to open its
     packet, mark it **Pass** or **Fail** in the popup, and then click
     **Submit review**.
   - On **AI Enabler**, click **Run agent**.

   When the banner says the step is done, click **Next step**.
5. **Review**: under **Proposed rules**, click **Review** and then
   **Approve** on each rule that you trust. A draft rule decides nothing.
6. **Compare**: see the scores side by side, and then click **Finish**.

To leave the wizard at any step, click **Leave guided mode**. Every page also
works on its own from the sidebar.

### Inspect a packet

On **Manual review**, click a row in the grid to open the packet in a popup.
On **Compare** and **AI Enabler**, click a packet number. The popup shows the
packet one protocol section at a time, such as
**PDU header** and **PDU body** for DIS, or **IPv6 header** and **Upper layer**
for IPv6. Click a section's title to open or close it. Click **Show bytes**
in a section to see its hex. A CSV row has no bytes, so it has no
**Show bytes**. The popup shows values as they are. It never marks the
planted fault. Opening a packet doesn't select its row. Press Esc to close the
popup.

### Review packets one at a time

On **Manual review**, the popup holds the verdict inputs under the packet:

- Click **Pass**, or type a reason and click **Fail**. **Fail** stays
  disabled until the reason has text.
- To name the failing field, click its name in the packet, or choose it in
  **Field**.
- A verdict replaces the packet's earlier one for the requirement, and the
  popup moves on to the next row. **Remove** clears the packet's verdict.
- **Previous** and **Next**, or the Left and Right arrow keys, move through the
  rows in the table's order, after any sorting and filtering. The arrow keys do
  nothing while you type in a box.

To mark several packets at once, select their checkboxes in the table, and
then click **Pass** or **Fail** under it.

### Find your way around

The sidebar follows the AI Enabler architecture diagram in
`requirements/architecture.png`, with a Mermaid version in
`docs/architecture/ai-enabler.md`. It has two headings:

- **JANETT Module**: **Home**, **New check**, **Captures**, **Manual review**,
  and **Compare**.
- **AI Enabler**: **AI Enabler**, **RAG Knowledge**, and **Policies**.
  **Policies** holds the **Skills** and **Rules** tabs. The old `/skills` and
  `/rules` URLs redirect there.

### Follow the AI Enabler

![AI Enabler, with the agent's steps and the chain behind a finding](docs/screenshots/ai-analysis.png)

**AI Enabler** narrates each agent step in plain language as it happens.
Each card names who acted: **AI proposes**, **Code decides**, or
**You approve**. Headlines come from fixed templates. The model's own words
appear only under **Agent's reasoning**, and **Show raw** shows the step as
the API stores it.

- **Where this check is** shows the stages from capture to compare, and the
  stage the check has reached. Click a stage to read what happens there.
- **Why this finding** shows the chain from the requirement through the
  skill, the proposed rule, and its trial run, to your approval. Click a
  finding to see its chain.
- **Score** shows the agent's recall, precision, and false alarms against the
  planted faults, each with a sentence that explains the number.

### How an agent run works

An agent run has up to three roles. Code decides every verdict, finding,
and score. No role changes them.

- Before the controller plans, **Monitoring** summarizes the capture,
  **RAG Knowledge** retrieves spec passages and standard requirements, and
  **BAU** states what it expects compliant and noncompliant packets to look
  like. That brief starts the controller's round.
- The **controller** proposes rules and trial-runs them. After each round it
  decides to accept, revise the rule, re-run the observer, or stop. Rounds
  are automatic: a run takes another round only when the observer disputes a
  verdict with a verified citation, and it takes at most 3 rounds.
- The **observer** reviews the rules' verdicts packet by packet. For each
  packet, it agrees, disputes, or says it can't support an answer, and it
  cites the spec. It never overrides a verdict. An Ollama run's observer is
  `ornith-1.5:9b`, which the GPU gate runs beside a big model.
- The **Policy check** is optional. It is the critic. It upholds or challenges an observation, and
  cites the spec.

Set these in the run settings on **AI Enabler**:

| Setting              | What it does                                      | Default | Range |
| -------------------- | ------------------------------------------------- | ------- | ----- |
| **Observer packets** | How many packets the observer reviews.            | 8       | 0-50  |
| **Policy check**     | **Automatic**, **None**, or a model you choose.   | Automatic |     |

Set **Observer packets** to 0 to skip the observer. **Automatic** picks
`ornith-1.5:9b` when the run's model is an Ornith 35B model, `qwen3.6:latest`
for `ornith-1.5:9b`, and `ornith-1.5:35b-32k` for any other model. A GPU gate
runs the 9B model beside a 35B model, so a run never waits for the gate to swap
big models. A run stops after 900 seconds. Planning stops after 300 seconds,
or when the model returns two turns in a row with no text and no tool call.

**Show thinking** starts off for every run. Thinking is slower, and a small
model can spend whole turns on it without calling a tool.

Every role writes in the style of the approved style skill, `concise-writing`
by default. Prose has limits: 400 characters for a summary, 300 for an
explanation, and 200 for a reason. Longer text is cut at a sentence end.
Quotes are never cut.

The page shows two lanes, in the order the run works:

- **Observer** comes first. For each round, **Before the plan** shows the
  brief: Monitoring's capture summary, RAG Knowledge's passages, and BAU's
  clauses and expectation. **Packet reviews** then shows one card for each
  reviewed packet, with the rule's verdict, the observer's words, and the Policy
  check's reply.
- **Controller** shows each round's Planning, Policies, and Execution steps,
  and its decision. Searches that Planning makes itself stay here, labeled
  Monitoring or RAG Knowledge.

The model's own words are labeled.

### Citations

A rule cites the spec text that supports it. Code checks each quote against
the spec and gives the citation one status:

- **Verified**: the quote appears exactly in the cited page or section.
- **Unverified**: code can't check the quote. For DIS, the chip says
  "Quote needs the DIS spec" until you mount the standard.
- **Invalid**: the quote isn't in the cited place, with a reason such as
  "Quote not found in RFC 8200 §3".

A finding whose rule has no verified citation is **inconclusive**. It stays
visible, but it counts toward neither recall nor false alarms.

Click a citation chip on **Rules**, **Compare**, or **AI Enabler** to open a
popup with the whole page or section and the quote highlighted. Press Esc, or
click the close button, to dismiss it.

The seed rules carry RFC quotes in the repository. For DIS, they carry only
a page and passage location, never the standard's text. The agent finds
passages with a hybrid search: keyword and vector results combine, so a
query matches meaning as well as words. Ollama computes the vectors, with the
model in `JANETT_EMBED_MODEL`.

### Read the rules

On **Policies**, the **Rules** tab shows each rule as a plain-language sentence, such as "Declared
length (bytes) must equal captured length (bytes).", grouped by requirement.
Filter by requirement and status, or search by ID, title, or sentence. To see a
rule as the API stores it, click **Show JSON**.

To stop an approved rule from running, click **Retire** on it. Retiring is
final. To bring the rule back, edit it and approve the new version. The API
edits rules through `PUT /rules/{id}/{version}`.

### Compare the results

![Compare, with manual review, the AI agent, and the approved rules side by side](docs/screenshots/compare.png)

**Compare** puts manual review, the AI agent, and the approved rules side by
side for one capture, with a one-sentence summary for each requirement. Click
**Run approved rules** to fill the third column. To read what a number means
for that requirement, hold the pointer over it or open **Why these scores**.
The manual column lists your reason for each packet you failed, with the
agent's reason beside it when the agent flagged the same packet. Its **Why
these scores** also counts your passes: a pass on a clean packet counts as
correct, and one on a faulty packet as a miss.
**Export JSON** and **Export CSV** download the verdicts of the selected
rules run, the one that **Run approved rules** made or that you picked from
the earlier runs. They don't export the comparison.

## IPv6

Janett AI checks IPv6 as a second protocol beside DIS. The checks come from
the IPv6 RFCs and from the AI-Enabled JANETT IPv6 notebook, whose labeled
example ships with the app.

![Home with the IPv6 hello worlds](docs/screenshots/home-ipv6.png)

### Choose a requirement

On **Home**, click **IPv6** in the **DIS / IPv6** switch to show the IPv6
hello worlds. Open `/?protocol=ipv6` to start on IPv6. Each hello world
generates a small capture with one planted fault:

| Requirement | What the hello world plants                                   |
| ----------- | ------------------------------------------------------------- |
| `IP6.1`     | A packet whose version isn't 6.                               |
| `IP6.2`     | A field that overflows its width, such as Hop Limit.          |
| `IP6.3`     | A multicast source address.                                   |
| `IP6.4`     | A payload length that doesn't match the captured payload.     |
| `IP6.5`     | A Next Header that doesn't match the upper-layer protocol.    |

`IP6.2` is a CSV, because a field's width can't overflow on the wire. The
others are pcaps. The wizard, **Manual review**, **AI Enabler**, and
**Compare** work the same as for DIS.

### Upload a capture

On **Captures**, choose **IPv6** under **Protocol** before you upload. An
IPv6 upload is either of the following:

- **A classic pcap.** Janett AI reads the IPv6 packets, including extension
  headers. A pcap with IPv4 packets, such as DIS, and no IPv6 packets is
  refused with "This capture holds IPv4 packets, such as DIS, not IPv6. Choose
  DIS." A file with no packets at all is refused with "The upload has no IPv6
  packets." Capture without the 4-byte Ethernet frame check sequence (FCS);
  Janett AI reads trailing FCS bytes as payload, so IP6.4 fails each packet.
- **A CSV in the notebook's format.** Name the file `.csv`. One row is one
  packet, and the file has a header row.

A CSV needs a `version` column and a `src` column. The other columns are
optional. Header matching ignores case and surrounding spaces, and accepts
the notebook's aliases:

| Field                | Accepted headers                                                      |
| -------------------- | --------------------------------------------------------------------- |
| `version`            | `version`, `ipv6.version`, `ip_version`, `ipv6 version`               |
| `traffic_class`      | `traffic_class`, `traffic class`, `ipv6.tclass`, `trafficclass`       |
| `flow_label`         | `flow_label`, `flow label`, `ipv6.flow`, `flowlabel`                  |
| `payload_length`     | `payload_length`, `payload length`, `ipv6.plen`, `payloadlength`      |
| `next_header`        | `next_header`, `next header`, `ipv6.nxt`, `nextheader`                |
| `hop_limit`          | `hop_limit`, `hop limit`, `ipv6.hlim`, `hoplimit`                     |
| `src`                | `src`, `ipv6.src`, `source`, `source address`, `src_ip`, `source_address` |
| `dst`                | `dst`, `ipv6.dst`, `destination`, `destination address`, `dst_ip`, `destination_address` |
| `src_port`           | `src_port`, `source_port`, `tcp.srcport`, `udp.srcport`               |
| `dst_port`           | `dst_port`, `destination_port`, `tcp.dstport`, `udp.dstport`          |
| `ts_ns`              | `timestamp`, `time`, `frame.time_epoch`                               |
| `icmp_type`          | `icmp_type`, `icmpv6.type`, `icmpv6 type`                             |
| `icmp_code`          | `icmp_code`, `icmpv6.code`, `icmpv6 code`                             |
| `upper_protocol`     | `upper_protocol`, `protocol`                                          |
| `captured_payload_length` | `captured_ipv6_payload_length`                                   |
| `capture_complete`   | `capture_complete`                                                    |

An empty cell, or one that isn't a number, is a missing value. Two columns
for the same field are an error, and so is a file with more than 5,000 rows.
Split a larger capture before you upload it.

### Add ground truth with `Compliance_Truth`

An uploaded pcap has no ground truth, so its checks show findings without
recall or precision. A CSV can carry its own. Add a `Compliance_Truth`
column, and label each row `1` for compliant or `0` for noncompliant. Leave a
row empty to leave it unlabeled. The column also accepts `true`, `yes`,
`pass`, and `compliant`, or `false`, `no`, `fail`, and `noncompliant`. A CSV
with at least one labeled row shows a **Labeled** chip on its capture card.
**Compare** then scores it against the labels in one row, **All IPv6 checks**,
and counts the rows labeled `0` as the noncompliant packets.

### Read "not evaluated"

A rule can't decide a packet that lacks the field it checks. A CSV row with
an empty `hop_limit` is an example, and so is a pcap cut short by its
snap length. Janett AI never counts such a packet as a pass or a failure. The
verdict counts it as **not evaluated** and names the missing field, such as
"1 not evaluated (missing hop limit)". The count is in the **Not evaluated**
column of the **Compare** results table.

### Try the notebook example

On **Home**, with **IPv6** chosen, click **Try it** on **Notebook example**.
It is the notebook's 10 packets as a labeled CSV: 5 are labeled noncompliant,
2 are labeled compliant, and 3 are unlabeled. It covers every IPv6 requirement,
so the wizard opens at **Requirement (use case)**.

The labels cover all five IPv6 checks, but a guided check covers the one use
case that you choose, so it can find only the packets that break that use
case. A check of IP6.1 alone scores 20 %, 1 of the 5 noncompliant packets,
even when it finds every IP6.1 fault. The score says so wherever it appears.
In **Manual review**, use **Flag as** to flag a packet under any IPv6 use
case.

To see the scores without the wizard, open **Compare**, choose the capture,
and click **Run approved rules**. The approved seed rules find all 5
noncompliant packets with no false alarms, and the results table shows the
rows with a missing field as not evaluated.

![Compare, scoring the notebook example against its labels](docs/screenshots/compare-ipv6.png)

## Models

The default model is `ornith-1.5:35b-32k`, which runs on a local Ollama
server. It's `ornith-1.5:35b` with a 32,768-token context window, which
[Download the models](#3-download-the-models) builds. `ornith-1.5:35b`, with
its 8,192-token window, stays in the model list. An agent run keeps its
history within the model's window: 8,000 characters at 8,192 tokens, and up to
60,000 at 32,768.

On a host where a GPU gate fronts Ollama, such as the DGX, the gate refuses
`ollama create` and any model it hasn't calibrated. Build the variant through
Ollama's private port, then calibrate it before you use it:

```bash
OLLAMA_HOST=127.0.0.1:11435 ollama create ornith-1.5:35b-32k -f Modelfile.32k
```

The `api` container reaches Ollama through two variables:

- `JANETT_OLLAMA_HOST` is the address of Ollama's native API, which the agent
  uses. It defaults to `http://host.docker.internal:11434`.
- `JANETT_OLLAMA_URL` is Ollama's OpenAI-compatible `/v1` endpoint, which
  drafting and explanations use. It defaults to
  `http://host.docker.internal:11434/v1`.

`JANETT_EMBED_MODEL` sets the Ollama model that embeds spec passages for
search. It defaults to `bge-m3`, so pull it with `ollama pull bge-m3`. Set it
to `hash` to use a built-in embedder that needs no model, which is useful
offline and in tests. Search quality is lower with `hash`.

`JANETT_LLM_MODEL` sets the model for drafting and explanations. You choose
the agent's model on the **AI Enabler** tab.

Claude is optional. Set `ANTHROPIC_API_KEY` in `.env` to show Claude in the
model list.

## Skills

The agent follows skills, which ship in `src/janett_ai/skills/`. A skill has a
`kind`:

- A `protocol` skill, the default, briefs Planning on the requirements in its
  `covers` list.
- A `style` skill says how every role writes. It has no `covers`, `tools`, or
  `rule_kinds`, and its body is at most 800 characters. Every role reads the
  newest approved one. The built-in `concise-writing` skill distills the
  [Google developer documentation style guide](https://developers.google.com/style).

The API seeds a built-in skill only when no version of that skill exists, so an
existing database keeps its versions. To pick up updated built-in skills, do one of
the following:

- Delete the data volumes with `docker compose down -v`. This deletes all
  captures, reviews, and rules.
- On **Policies**, on the **Skills** tab, paste the new text and save it as a new version.
