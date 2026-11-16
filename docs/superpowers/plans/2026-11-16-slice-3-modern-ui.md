# Slice 3: modern, explainable front end implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give janett-ai a modern, low-code look built from Magic UI
components inside Python Dash. Make every step of the agent's work and of the
method (AI proposes, code decides, you approve) explain itself.

**Architecture:** A component package, `janett_ui`, wraps Magic UI React
components as Dash components. It's built from `frontend/` by npm, and the
Docker image builds it in a Node stage. A pure Python module,
`janett_ai.ui.narrate`, turns API payloads into narrated steps, evidence
chains, and score explanations. Dash Pages gives each screen a URL inside a
sidebar shell.

**Tech Stack:** Python 3.12, Dash 4.5 (Dash Pages), React 18 with TypeScript,
Magic UI (shadcn registry), Tailwind CSS v4, `motion`, webpack and
`dash-generate-components`, `@fontsource/inter` and `@fontsource/jetbrains-mono`,
Playwright for Python.

**Spec:** `docs/design.md`: decisions D25–D31, building on D1–D24.

## Global constraints

- The UI stays Python Dash: screens, routing, and callbacks are Python. React
  code is limited to the `janett_ui` components.
- Use real Magic UI source, installed from its registry (for example
  `npx shadcn@latest add "https://magicui.design/r/animated-beam.json"`)
  into `frontend/src/magicui/`. Keep Magic UI's MIT notice in
  `frontend/LICENSE-magicui`.
- No network calls from the browser: no CDNs, no Google Fonts. Fonts come from
  `@fontsource` and are bundled.
- Every animation respects `prefers-reduced-motion: reduce`.
- Theme: dark first with a light toggle. The palette is neutral (Tailwind
  `zinc`) with one accent (`violet-500`). Text is Inter; packet data is
  JetBrains Mono.
- Narrated headlines come from fixed templates (D28), never from an extra LLM
  call. Model text is shown only as "Agent's reasoning".
- Actor labels are exactly **AI proposes**, **Code decides**, and **You
  approve** (D30).
- No Vercel, Supabase, or Linear. Hosting is Docker on the DGX, reached over
  Tailscale.
- Generated build output (`src/janett_ui/`, `src/janett_ai/ui/assets/janett.css`)
  is gitignored. The hatch build includes it as `artifacts`, so wheels and the
  image still contain it.
- Prose, UI text, and docstrings follow the Google developer documentation
  style.
- Conventional commits; each commit ends with a Co-Authored-By trailer naming
  the model that wrote it.

## Review focus

1. Polling re-renders the **AI analysis** page every second while a run is
   running. Expected: cards don't re-animate, an open **Show raw** expander
   stays open, and only new steps animate in. Tested in Tasks 1 and 8.
2. A run with no findings, a failed or stopped run, and a capture with no
   ground truth. Expected: the timeline, canvas, why panel, and score cards
   each show a clear state, never an empty box or "0 %" for missing ground
   truth. Tested in Tasks 2 and 3.
3. A very large tool result (a `query_packets` with 50 rows). Expected: the
   card shows a short summary and evidence chips capped at 10. The full JSON
   is only in **Show raw**. Tested in Task 2.
4. A deep link to a run that doesn't exist (`/runs/999`). Expected: a
   friendly "No run 999" panel with a link to **AI analysis**, not a crash.
   Tested in Task 3.
5. Reduced motion is set. Expected: no motion, and content appears at once.
   Tested in Task 1.

---

## File structure

| Path | Responsibility |
|---|---|
| `frontend/` | `package.json`, webpack, TypeScript, Tailwind, Magic UI source, the `janett_ui` components |
| `frontend/src/lib/components/*.tsx` | One Dash component per file |
| `src/janett_ui/` | Generated Dash Python package and bundle (gitignored) |
| `src/janett_ai/ui/assets/janett.css` | Generated Tailwind CSS (gitignored); Dash serves `assets/` |
| `src/janett_ai/ui/narrate.py` | Pure functions: step narration, why chain, workflow stages, score explanations |
| `src/janett_ai/ui/shell.py` | Sidebar, header, theme toggle, page registration |
| `src/janett_ai/ui/pages/*.py` | One page per screen: `layout(**params)` and callbacks |
| `tests/ui/test_narrate.py`, `tests/ui/test_janett_ui.py` | Unit tests |
| `tests/e2e/` | Playwright suite (marker `e2e`) |

---

### Task 1: The `janett_ui` component package (prototype part 1)

**Files:**
- Create: `frontend/` (package.json, tsconfig, webpack config, Tailwind
  entry `frontend/src/styles.css`, `frontend/LICENSE-magicui`),
  `frontend/src/lib/components/{StepTimeline,WorkflowCanvas,NumberTicker,BorderBeam,ShimmerButton}.tsx`,
  `frontend/src/lib/index.ts`
- Modify: `pyproject.toml` (hatch `artifacts`), `.gitignore`, `.dockerignore`,
  `Dockerfile` (Node 22 stage), `CLAUDE.md` (build commands)
- Test: `tests/ui/test_janett_ui.py`

**Interfaces:**
- Produces: Python classes in `janett_ui`. Every component accepts `id` and
  `className`.
  - `StepTimeline(steps: list[dict], open_keys: list[str] = [])`. Each step is
    `{"key": str, "kind": "model"|"tool"|"error", "headline": str, "actor": "ai"|"code"|"human"|None, "reasoning": str|None, "evidence": [{"label": str, "value": str}], "raw": str|None}`.
    It renders cards with Magic UI's animated list. **Only keys not seen
    before animate in.** It keeps its own open or closed state for each key's
    **Show raw** expander across prop updates, and writes it back to the
    `open_keys` prop. An error card is red. A card whose `actor` is set shows
    the actor badge.
  - `WorkflowCanvas(nodes: list[dict], edges: list[list[str]], active: str|None, done: list[str], selected: str|None)`.
    Each node is `{"id", "label", "actor": "ai"|"code"|"human"|"data"}`. It
    renders nodes in a horizontal flow with Magic UI animated beams on edges
    that lead into `active`. Done nodes get a check. Clicking a node sets
    `selected`.
  - `NumberTicker(value: float|None, suffix: str = "", decimals: int = 0)`.
    `None` renders "—" without animating.
  - `BorderBeam(children, active: bool)`. The beam runs only when `active` is
    true.
  - `ShimmerButton(children, n_clicks: int = 0, disabled: bool = False)`.
- The `frontend` npm scripts:
  - `npm run build` produces `src/janett_ui/` (bundle, `metadata.json`,
    Python wrappers) and `src/janett_ai/ui/assets/janett.css`.
  - Tailwind sources both `frontend/src` and `src/janett_ai/ui/**/*.py`, so
    Tailwind classes written in Python `className` strings are kept.

- [ ] **Step 1: Scaffold `frontend/`** from the structure of Plotly's
  `dash-component-boilerplate`: TypeScript, webpack, and
  `dash-generate-components`. Use React 18. Install `motion`, `clsx`,
  `tailwind-merge`, `@fontsource/inter`, `@fontsource/jetbrains-mono`, and
  `@radix-ui/react-icons`. Install the Magic UI items `animated-beam`,
  `animated-list`, `number-ticker`, `border-beam`, and `shimmer-button` from
  the registry into `frontend/src/magicui/`. Commit `package-lock.json`.
- [ ] **Step 2: Write the failing tests** in `tests/ui/test_janett_ui.py`:
  - `test_components_import`: each class exists in `janett_ui`, and building
    it with the props above passes Dash prop validation. For example,
    `StepTimeline(id="t", steps=[...])`.
  - `test_bundle_served`: `janett_ui._js_dist` names an existing file.
  - `test_css_built`: `src/janett_ai/ui/assets/janett.css` exists and contains
    `prefers-reduced-motion`.
- [ ] **Step 3: Implement the five components.** In `StepTimeline`, track seen
  keys in a `useRef` set, so only new keys get the animated-list entrance.
  Every motion uses `useReducedMotion()` from `motion`, and reduced motion
  turns animation off.
- [ ] **Step 4: Build.** Run `npm --prefix frontend ci && npm --prefix frontend run build`,
  then `uv run pytest -q`. Expected: all tests pass.
- [ ] **Step 5: Docker.** Add a `node:22-slim` stage that runs
  `npm ci && npm run build` and copies `src/janett_ui` and
  `src/janett_ai/ui/assets/janett.css` into the Python build stage before
  `uv sync`. Run `docker compose build` and confirm it succeeds.
- [ ] **Step 6: Commit** `feat: add the janett_ui Magic UI component package`.

---

### Task 2: Narration and explanations (pure Python)

**Files:**
- Create: `src/janett_ai/ui/narrate.py`
- Test: `tests/ui/test_narrate.py`

**Interfaces:**
- Consumes: the API payload shapes. A step is `{step, kind, content}`.
  - Model content is `{text, thinking, tool_calls: [{id, name, arguments}]}`.
  - Tool content is `{name, arguments, result}`.
  - Error content is `{message}`.
  - A finding is `{requirement, packets, note, rule_id, rule_version}`.
  - A proposed rule is `{id, version, status, kind, title, cites, params}`.
  - Score rows are `{requirement, planted, detected, false_alarms, precision, recall}`.
  - Compare rows are as returned by `GET /captures/{id}/compare`.
- Produces:
  - `narrate_step(step: dict) -> dict`: a `StepTimeline` item. `key` is
    `str(step["step"])`. `raw` is the pretty JSON of `content`, cut to 20 000
    characters. Evidence is capped at 10 chips.
  - `narrate_run(run: dict) -> list[dict]`.
  - `WORKFLOW_NODES: list[dict]` and `WORKFLOW_EDGES: list[list[str]]` (below).
  - `STAGE_DETAILS: dict[str, dict]`, keyed by node id, each
    `{"title", "actor_label", "what", "inputs", "outputs"}`.
  - `canvas_state(run: dict | None) -> tuple[str | None, list[str]]`: the
    active node and the done nodes.
  - `why_chain(finding: dict, run: dict, requirement: dict, proposed: list[dict]) -> list[dict]`:
    six links, each `{"stage", "actor_label", "title", "detail"}`.
  - `explain_score(row: dict | None, who: str) -> dict[str, str]`: one
    sentence each for `recall`, `precision`, and `false_alarms`. `who` is
    "you", "the agent", or "the approved rules".
  - `compare_summary(row: dict) -> str`: one sentence comparing manual review
    with the AI for one requirement.

Workflow nodes, exactly (id, label, actor):
`capture` "Capture" data → `skill` "Skill" human → `agent` "Agent" ai →
`rules` "Proposed rules" ai → `approval` "Your approval" human →
`verdicts` "Verdicts" code → `compare` "Compare" data.
Actor labels: ai → "AI proposes", code → "Code decides", human → "You
approve", data → "Input".

Headline templates (the spec fixes this copy; `{}` are values from the step):

| Step | Headline |
|---|---|
| model with tool calls | "Decided to call {tool names joined with ', '}" |
| model with no tool calls | "Replied without calling a tool" |
| `list_requirements` | "Read the target requirement: {id}, {title}" |
| `capture_summary` | "Looked at the capture: {dis_packets} DIS packets from {n} senders" |
| `query_packets` | "Searched the packets: {matched} match {conditions}" ("all packets" with no conditions; each condition as `{field} {op} {value}`) |
| `search_spec`, found | "Searched the DIS standard for “{query}”: {n} excerpts" |
| `search_spec`, not mounted | "Tried to search the DIS standard, but it isn't mounted" |
| `propose_rule`, saved | "Proposed rule {rule_id}: {title}" |
| `trial_run`, fail | "Tested {rule_id}: it failed on {failed} of {checked} packets" |
| `trial_run`, pass | "Tested {rule_id}: it passed on all {checked} packets" |
| `finish` | "Finished with {n} finding(s)" ("Finished with no findings" when 0) |
| any tool with `error` in its result | "{tool} returned an error: {first line of error}" |
| error step | "The run stopped: {message}" |

Actor for each card: model steps and `propose_rule` are "ai"; `trial_run`,
`query_packets`, `capture_summary`, `list_requirements`, and `search_spec` are
"code"; error steps have no actor. Evidence chips:
- packets (first 10, then "+N more")
- fields named in `where` or `fields`
- `rule_id`
- `outcome`

- [ ] **Step 1: Write the failing tests.**
  - One test per template row, using the real payload shapes. Copy them from
    `tests/api/test_contract.py`'s run, or build them by hand in that shape.
  - `test_large_result_caps_evidence_and_raw`: 50 rows give at most 10 chips,
    and `raw` is no longer than 20 000 characters.
  - `test_why_chain_six_links_in_order`: the stages are requirement, skill,
    rule, trial, packets, and approval. The approval detail says "Not
    approved yet" when the rule status is `draft`.
  - `canvas_state` cases:
    - `None` gives `("capture", [])`.
    - A running run with no proposals gives `("agent", ["capture", "skill"])`.
    - A done run with a draft rule gives `("approval", [... "rules"])`.
    - A done run with an approved rule gives `("verdicts", [... "approval"])`.
    - A failed run makes `agent` active.
  - `explain_score`:
    - With `recall` 1.0, planted 2, and detected 2, the recall sentence
      contains "found 2 of the 2 planted faults".
    - With no ground truth (`row None`), every sentence is "No planted faults
      to score against."
  - `compare_summary`: a row with AI at recall 1.0 in 21 s and manual at 0.0
    in 11 s gives "On UC1.4, the agent found the planted fault in 21 s;
    manual review missed it (11 s)." Also test the "Not run" variants.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `uv run pytest -q` and confirm everything passes.**
- [ ] **Step 5: Commit** `feat: narrate agent steps and explain scores`.

---

### Task 3: App shell, pages, and the new AI analysis page (prototype part 2)

**Files:**
- Create: `src/janett_ai/ui/shell.py`, `src/janett_ai/ui/pages/__init__.py`,
  `src/janett_ai/ui/pages/ai.py`
- Modify: `src/janett_ai/ui/app.py`, `src/janett_ai/ui/agent.py` (keep its
  client-calling helpers; the page uses them),
  `tests/ui/test_callbacks.py` (the layout-id test walks every page's layout)
- Test: `tests/ui/test_pages.py`, `tests/ui/test_agent.py`

**Interfaces:**
- Consumes: Tasks 1 and 2; the existing `ApiClient`.
- Produces:
  - `create_dash(client)` uses `use_pages=True, pages_folder=""` and
    registers pages with `dash.register_page(module, path=..., layout=...)`.
    The pages are:
    - `/` → **AI analysis**, until Task 4 adds Home.
    - `/ai` and `/runs/<run_id>` → **AI analysis**.
    - `/captures`, `/manual`, `/compare`, `/skills`, and `/rules` → the
      existing screens, unchanged inside the new shell for now.
  - The shell:
    - A left sidebar with links in the order Home (later), New check
      (later), Captures, Manual review, AI analysis, Compare, Skills, Rules.
    - A header with the app name and a light/dark toggle. A clientside
      callback sets `data-theme` on `<html>`, and the choice persists in
      `dcc.Store(storage_type="local")`.
    - The shared `#alert`.
  - The **AI analysis** page layout, top to bottom:
    1. A controls card (capture, use case, model, **Show thinking**,
       `ShimmerButton` **Run agent**, **Stop**, earlier runs), wrapped in a
       `BorderBeam` that's active while the run is running.
    2. A `WorkflowCanvas` from `WORKFLOW_NODES` and `canvas_state(run)`.
       Clicking a node shows its `STAGE_DETAILS` in a side card with the
       actor badge.
    3. Two columns:
       - Left: the `StepTimeline` from `narrate_run(run)`.
       - Right: the findings list. Selecting a finding shows its
         `why_chain` as a vertical chain of six linked cards. Below that,
         the proposed rules with **Review** and **Approve**, and score cards
         with `NumberTicker` and the `explain_score` sentences, shown only
         for a `done` run.
  - `/runs/<run_id>` loads that run. For a missing run, it shows "No run
    {id}" with a link to `/ai`.

- [ ] **Step 1: Write the failing tests.**
  - `test_pages_registered`: `dash.page_registry` has the paths above.
  - `test_every_callback_id_exists_in_some_page_layout`: replaces the old
    single-layout check and walks the shell plus every page layout.
  - `test_run_page_missing_run`: the layout for `run_id="999"`, with a client
    whose `agent_run` raises a 404 `ApiError`, contains "No run 999".
  - `test_ai_page_renders_real_payload`: feed the real API payload from the
    contract test fixture into the page's render function. The output has
    a `StepTimeline` with one item per step, a `WorkflowCanvas` whose
    `active` is "approval", and why-chain cards.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.** The poll callback updates
  `StepTimeline.steps` and the canvas props only; it doesn't rebuild the
  page. That's what keeps open expanders open.
- [ ] **Step 4: Run `uv run pytest -q` and `uv run ruff check` and confirm
  both pass.** Then bring the stack up and click through **AI analysis** with
  `ornith-1.5:9b` in a headless browser. Capture screenshots of a running
  run, a finished run, and a selected why chain. Put them in the report.
- [ ] **Step 5: Commit** `feat: add the app shell and the explainable AI analysis page`.

**Checkpoint (controller):** deploy to the Tailscale stack, send Marty the
screenshots and the URL, and wait for approval of the look before Task 4.
Change requests become a fix round on Tasks 1–3.

---

### Task 4: Home dashboard

**Files:**
- Create: `frontend/src/lib/components/BentoGrid.tsx` (with `BentoCard`),
  `src/janett_ai/ui/pages/home.py`
- Modify: `src/janett_ai/ui/app.py` (`/` → Home)
- Test: `tests/ui/test_pages.py`, `tests/ui/test_janett_ui.py`

**Interfaces:**
- Produces:
  - `BentoGrid(children)` and `BentoCard(name, description, href, children, className)`
    from Magic UI `bento-grid`.
  - The Home page holds:
    - **New check**: a large `ShimmerButton` linking to `/new`.
    - **Recent captures**: the latest 5, each linking to `/compare?capture=<id>`.
    - **Latest agent runs**: the latest 5, each with its status, requirement,
      model, and recall as a `NumberTicker`, linking to `/runs/<id>`.
    - **Skills**: name, version, and status, linking to `/skills`.
    - **How it works**: a small `WorkflowCanvas` with the three actor labels.
  - Data comes from existing client calls. `client.agent_runs` needs a
    capture id today, so add `GET /agent-runs?limit=5` (API) and
    `ApiClient.recent_agent_runs(limit)`.

- [ ] Steps: failing tests for the page content with a `FakeClient` and the
  new API route (newest first, limit honored), implement, run the suite,
  commit `feat: add the home dashboard`.

---

### Task 5: New check wizard

**Files:**
- Create: `frontend/src/lib/components/Stepper.tsx`, `src/janett_ai/ui/pages/new_check.py`
- Test: `tests/ui/test_pages.py`

**Interfaces:**
- Produces:
  - `Stepper(steps: list[{"id", "label"}], active: str, done: list[str])`,
    in Magic UI style. Clicking a done step sets `active`.
  - `/new`, with the steps `capture`, `usecase`, `mode`, `run`, `review`,
    and `compare`:
    1. **Capture**: pick a capture, or generate one with fault toggles.
    2. **Use case**: one card per requirement with `drafting == "now"`,
       showing its title, text, and the skill that covers it.
    3. **Mode**: **Manual**, **AI**, or **Both**.
    4. **Run**:
       - Manual or Both opens the Manual review screen inline for that
         capture, with the requirement preselected.
       - AI or Both starts the agent and shows the live timeline.
    5. **Review**: the proposed rules to approve, with the why chain.
    6. **Compare**: the comparison for that capture and requirement, then
       a link to the full **Compare** page.
  - Wizard state lives in one `dcc.Store` (`{capture_id, requirement_id, mode, run_id, review_id}`).

- [ ] Steps: failing tests for the state transitions as pure helpers
  (`next_step(state)`, `can_advance(state, step)`) and the step layouts with a
  `FakeClient`, implement, run the suite, commit
  `feat: add the new check wizard`.

---

### Task 6: Compare redesign

**Files:**
- Modify: `src/janett_ai/ui/compare.py` (becomes `pages/compare.py`)
- Test: `tests/ui/test_compare.py`

**Interfaces:**
- Produces:
  - A summary card at the top, with one `compare_summary` sentence per
    requirement that has an AI or manual side.
  - The comparison table:
    - Scores are `NumberTicker`s.
    - Each score cell has an `explain_score` sentence as a `title` tooltip,
      and below the table as a short legend.
    - `/compare?capture=<id>` preselects the capture.
  - The approved-rules run section stays, restyled.

- [ ] Steps: failing tests (summary sentences present, tooltip text present,
  query-param preselect), implement, run the suite, commit
  `feat: explain scores on the compare page`.

---

### Task 7: Restyle the remaining screens

**Files:**
- Modify: `src/janett_ai/ui/{manual,skills}.py` and the captures and rules
  layouts in `app.py`. Move each into `pages/`.
- Test: the existing UI tests (behavior unchanged)

- [ ] Restyle **Captures** (cards, toggle chips for faults, a `ShimmerButton`
  **Generate capture**), **Manual review** (styled table, monospace packet
  cells, flag chips, explained score cards), **Skills** (an editor card with
  a monospace textarea and status badges), and **Rules** (rule cards with
  actor and status badges).
- [ ] Behavior stays the same: existing tests pass unchanged except for
  imports. The layout-id test passes.
- [ ] Commit `feat: restyle captures, manual review, skills, and rules`.

---

### Task 8: Browser tests, docs, and Docker

**Files:**
- Create: `src/janett_ai/testing.py` (`ScriptedChat`, a deterministic
  `ChatProvider` that replays a fixed happy path for any requirement),
  `tests/e2e/conftest.py`, `tests/e2e/test_walkthrough.py`
- Modify: `src/janett_ai/llm.py`: `available_models` adds
  `{"id": "scripted:demo", "label": "Scripted demo (no model)"}` only when
  `JANETT_SCRIPTED_MODEL=1`, and `chat_provider` builds `ScriptedChat` for it.
  Also `pyproject.toml` (marker `e2e`, `addopts` excludes it), `README.md`,
  `CLAUDE.md`, and `docs/architecture/containers.md` (note the Node build
  stage; render).

**Interfaces:**
- The e2e fixtures:
  - Start the API (uvicorn) and the UI (Dash dev server, `debug=True`) in
    threads on free ports, with a temporary database and
    `JANETT_SCRIPTED_MODEL=1`.
  - Launch Chromium through Playwright. The executable comes from env
    `JANETT_CHROMIUM` when set; on this DGX that's
    `/home/martymanny/.cache/ms-playwright/chromium-1254/chrome-linux-arm64/chrome`.
- Tests:
  - `test_every_page_loads_without_callback_errors`: visit each sidebar link,
    and assert no Dash error indicator and no console errors.
  - `test_wizard_end_to_end`:
    1. Generate a capture with `bad_length`.
    2. Choose UC1.4 and Both.
    3. Flag the planted packet manually.
    4. Run the scripted agent.
    5. Approve its rule.
    6. Compare shows recall 100 % for the AI.
  - `test_open_raw_stays_open_while_polling`: open **Show raw** on step 1
    during a slowed scripted run, and assert it's still open after 3 polls.
  - `test_reduced_motion`: with `reduced_motion="reduce"`, the timeline cards
    have no running animation.

- [ ] Steps: write the e2e suite, run it with `uv run pytest -m e2e`, and fix
  what it finds. Update the README with new screenshots of Home, AI analysis,
  and Compare, saved under `docs/screenshots/`, plus the build steps. Run
  `docker compose -p janett-ai-s3 up -d --build --wait` with
  `JANETT_UI_PORT=18050`, click through once, then run
  `docker compose -p janett-ai-s3 down -v`. Commit
  `test: add browser walkthrough tests and document the new UI`.
