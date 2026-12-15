# janett-ai design

Status: accepted, 2026-11-16. Decisions D1–D18 come from a four-round design
review with Marty. D19–D24 and the amendments to D7 and D11 come from the
slice 2 review on the same day. D25–D31 come from the slice 3 review on the
same day, and D32–D35 from Marty's review of the slice 3 prototype.

## Goal

Build Janett AI, a small application that checks Distributed Interactive
Simulation (DIS, IEEE 1278.1-2012) network captures for conformance against a
defined set of use cases, and that demos well.

Janett AI applies the method of the AI-Enabled JANETT IPv6 notebook
(`requirements/AI_Enabled_JANETT_IPv6_Colab.ipynb`) to DIS:

1. An LLM drafts rules from the spec.
2. A critic reviews each draft.
3. A person approves it.
4. Deterministic code produces every verdict.
5. The LLM explains each failure.

## Why a rewrite

`~/repos/dis-janett` tried many capabilities at once: 15 `uv` workspace
packages, Kafka, Supabase, a separate React console, and live connections. It
is too heavy to run, change, or demo, and few of its capabilities trace to a
well-defined use case. janett-ai is a separate product and a new repository.
`dis-janett` stays as it is and serves as a source of proven code.

## Source material

- `requirements/Distributed Interactive Simulation Use Cases.docx`: the use
  cases. They define the scope of this product.
- `requirements/AI_Enabled_JANETT_IPv6_Colab.ipynb`: the method.

The use cases fall into seven groups:

| Group | Topic |
|---|---|
| 1 | PDU header and identification |
| 2 | Unique identification of simulations and objects |
| 3 | Heartbeats and time synchronization |
| 4 | Entity lifecycle and PDU sequence rules |
| 5 | Data content and enumeration compliance |
| 6 | Gateway behavior |
| 7 | Correlation of DIS with Cursor on Target (CoT) |

## Decisions

### Product and scope

- **D1. DIS captures first.** The workbench analyzes DIS captures by use-case
  group. IPv6 is a later second target. The notebook contributes its method,
  not its protocol. *Amended in slice 4:* IPv6 is now the second protocol
  (D36–D45).
- **D2. Offline analysis.** In v1, a person uploads a pcap and gets an
  analysis. Listening on UDP comes later.
- **D3. Generated demo captures.** The app builds DIS scenarios and writes
  them as pcaps with deliberate violations planted in them, for example a
  duplicate site and application number, a Detonation with no matching Fire,
  or a missed heartbeat. Because the violations are known, the captures serve
  both as demos and as ground truth for measuring LLM-drafted rules (precision
  and recall).
- **D4. Milestone order.**
  1. Groups 1 and 2: the first end-to-end slice. Deterministic checks prove
     the whole pipeline.
  2. Group 7, correlation: the showcase.
  3. Groups 3, 4, and 6, ordered by demo value.
  4. Group 5, which depends on SISO-REF-010 enumerations.
- **D5. Correlation gets its own design round** when milestone 2 starts. Open
  items: CoT input format, entity pairing between DIS and CoT, time and
  position tolerances, differing update rates, and how to report mission
  impact.

### Rules and verdicts

- **D6. Declarative rules first.** Rules are schema-validated JSON built from
  five kinds:
  - Field check: one field against a value, range, or set.
  - Cross-field check: a relation between fields of one PDU, such as PDU type
    and protocol family.
  - Uniqueness: no two active senders or objects share an identifier.
  - Sequence: PDU A is followed by PDU B within a time window.
  - Interval: a PDU repeats within its heartbeat interval.

  The LLM drafts rules. Fixed code evaluates them. Sandboxed check scripts,
  the notebook's approach, come later and only for checks these kinds can't
  express. A hosted container never runs code an LLM wrote.
- **D7. Lifecycle.** Rules share one lifecycle: `draft → reviewed →
  approved`. Only approved rules run. Approved versions are immutable. Each
  verdict records the rule version that produced it.

  *Amended in slice 2:* inside an agent run, the agent can **trial-run** its
  own draft rules against the capture. Trial results are labeled provisional,
  stay in the run's trace, and are never stored as verdicts.
- **D8. Traceability.** Each rule cites the requirement it checks. Each
  verdict cites its rule and carries the evidence: packet numbers and field
  values.
- **D9. No duplication of JANETT.** A coverage manifest lists the checks
  JANETT already performs. The LLM drafts rules only for the checks the
  manifest doesn't list. Reading JANETT's result files waits until their
  format is known.

### Reuse from dis-janett

- **D10. Copy, don't depend.** janett-ai copies, with their tests:
  - The DIS codec, PDU types, and PDU samples from `dis_pack`.
  - The seed rules for groups 1 through 4, as ground truth.

  janett-ai has no dependency on the `dis-janett` repository.

### Models

- **D11. One provider interface.** *Amended in slice 2:* local Ollama with
  `ornith-1.5:35b` is the default, and `ornith-1.5:9b` is the second choice.
  *Amended 2026-11-17:* the default was briefly `ornith-1.5:35b-32k`, the same
  weights with a 32,768-token context. It's back to `ornith-1.5:35b` until the
  agentic-os GPU gate calibrates the variant; the gate refuses uncalibrated
  models. *Amended 2026-11-18 (Q41):* the gate calibrated the variant, and
  `ornith-1.5:35b-32k` is the default again; `ornith-1.5:35b` stays a choice.
  Claude stays in the code and appears as a choice only when
  `ANTHROPIC_API_KEY` is set. OpenAI remains a configuration option. janett-ai contains no gpu-gate code. Once
  agentic-os kernel phase 1 places Ollama's port behind the gate, local calls
  are gated without any change here.

### Architecture and deployment

- **D12. Two services from one package.**
  - `janett_ai.core`: domain logic: codec, rules, evaluation, generator,
    and LLM calls. It has no web imports and is tested without the services.
  - `janett_ai.api`: FastAPI. Holds all logic access and the data volume.
  - `janett_ai.ui`: Dash. Talks only to the API, over HTTP.
- **D13. Docker Compose.** One image runs as two services, `api` and `ui`,
  with different commands. It runs on the DGX first and on any host with
  internet access without changes. Air-gapped sites aren't a requirement.
- **D14. Storage.** SQLite with `sqlite-vec` on one Docker volume holds runs,
  rules, verdicts, and the spec index. There is no Postgres and no Kafka.
  *Replaced in slice 6 by D58:* Postgres with `pgvector`.
- **D15. Licensed files.** IEEE 1278.1-2012 and SISO-REF-010 mount as a
  read-only volume at run time. They never enter git or the image. Without
  them, the app runs on the seed rules alone.
- **D16. Access.** The UI and API share one API key from the environment. The
  API refuses requests without it. There are no user accounts in v1.

### Outputs

- **D17. Results view and exports.** The Dash results view lists each verdict
  with its rule, the cited requirement, the evidence, and the LLM's
  explanation of each failure. Results export as JSON and CSV. The notebook's
  PDF test plan comes later.

### Tooling

- **D18.** Python 3.12, `uv`, a `src/janett_ai/` layout, `pytest`, and `ruff`
  for linting and formatting. The core package is built test first.

### Two modes: manual and intelligent

Every use case is shown two ways on the same capture, so a demo can compare a
person working by hand with the agent.

- **D19. Manual mode.** A person inspects the capture in a packet table,
  filters it, and flags packets against a requirement with a note. A timer
  runs from opening the capture to **Submit**. The scorer compares the flags
  with the planted faults.
- **D20. Intelligent mode: an agent loop.** `janett_ai.core.agent` holds a
  small agent loop, with no framework:
  1. The loop sends the skill's instructions and the allowed tools to the
     model.
  2. It runs each tool the model calls and returns the results.
  3. It repeats until the model calls `finish` or a limit stops it.

  The tools are `list_requirements`, `capture_summary`, `query_packets`,
  `search_spec`, `propose_rule`, `trial_run`, and `finish`. The agent proposes
  declarative rules only and never runs code it wrote (D6). A person approves
  its rules before they produce verdicts (D7).
- **D21. Skills.** A skill is a `SKILL.md` folder. Its frontmatter holds
  `name`, `description`, `covers` (requirement IDs), `tools`, and
  `rule_kinds`; its body holds instructions and example rules. Built-in
  skills ship under `skills/`, one per use-case group. Edits made in the UI
  are saved as new versions in SQLite and follow the rule lifecycle; only
  approved versions run. The app, not the agent, picks the skill that covers
  the chosen use case. Adding a use-case group means adding a skill, not code.
- **D22. One scorer for both modes.** Manual flags and agent findings are
  scored the same way against the planted faults: per requirement, the
  planted, detected, and falsely flagged packets, with precision, recall, and
  time taken.
- **D23. Screens.** The UI has six tabs: **Captures**, **Manual review**,
  **AI analysis**, **Compare**, **Skills**, and **Rules**. **AI analysis**
  shows the agent's trace live by polling the API once a second. **Compare**
  shows both modes for one capture side by side. The slice 1 **Results** tab
  merges into **AI analysis** and **Compare**.
- **D24. Agent limits and local first.** Each agent run is capped at 25 steps
  and 5 minutes and may call only the tools its skill allows. Only
  `propose_rule` writes to the database, and it writes drafts. Each run's full
  trace is stored for replay. Ornith's thinking mode is off by default, with a
  toggle. In the default setup, no data leaves the host.

### Slice 3: a modern, explainable front end

The UI stays Python Dash. It takes its look and motion from Magic UI, to give
the feel of a low-code product and to make every step of the method visible.

- **D25. Magic UI inside Dash.** A small component package, `janett_ui`, wraps
  Magic UI components as Dash components. Its React, TypeScript, and Tailwind
  v4 source lives in `frontend/`. A Node stage in the Docker build compiles it,
  so screens and callbacks stay in Python. The package holds:
  `WorkflowCanvas` (animated beam), `StepTimeline` (animated list, keyed by
  step so polling only appends), `NumberTicker`, `BorderBeam`,
  `ShimmerButton`, `BentoGrid`, and our own `Stepper`. Animations respect
  `prefers-reduced-motion`. Magic UI's MIT notice ships with the package.
- **D26. App shell and navigation.** A sidebar replaces the tabs. Each screen
  has a URL through Dash Pages; `/runs/<id>` opens a stored agent run. A
  **Home** screen is a bento dashboard of recent captures, the latest runs and
  their scores, and the skills, with a **New check** button. The look is dark
  first with a light toggle: a neutral palette, one accent color, Inter for
  text, and a monospace font for packet data.
- **D27. Guided wizard and workflow canvas.** **New check** opens a wizard:
  capture, use case, mode (manual, AI, or both), run, review, and compare. The
  workflow canvas shows the process as nodes (Capture, Skill, Agent, Proposed
  rules, Your approval, Verdicts, Compare) and highlights where a check is. It
  is read-only. The sidebar still opens every screen directly.
- **D28. Narrated agent steps.** The **AI analysis** trace becomes a timeline
  of cards. Each card has a plain-language headline built from a fixed
  template for its tool call, the model's own text labeled as its reasoning,
  evidence chips for packets, fields, and values, and a **Show raw** expander.
  Templates write the headlines, so they can't invent anything.
- **D29. Why this finding.** Beside the timeline, a panel shows the chain
  behind each finding: requirement text, skill, rule, trial run, failing
  packets, and approval (D8).
- **D30. Who does what.** Each canvas node explains its stage and labels the
  actor: **AI proposes**, **code decides**, or **you approve**. Scores carry
  plain-language explanations, and **Compare** opens with a one-sentence
  summary of manual against AI.
- **D31. Browser tests.** A Playwright suite in `tests/e2e`, marked `e2e` and
  left out of the default run, starts the API and UI with a scripted model and
  clicks through the wizard and every screen. It fails on any callback error.

- **D32. A hello world for every use case.** Each use case with a planted
  fault gets a hello-world scenario: a capture of 10 to 15 packets with
  exactly one fault, a one-paragraph explanation of the requirement, and a
  guided path through manual review, the agent, and the comparison. The
  hello-world library is the centerpiece of **Home** and the wizard's default
  starting point. UC2.3 shows "Coming later" until the generator can plant
  its fault.
- **D33. Readable rules.** Rules read as plain-language sentences generated
  from templates, for example "Declared length (bytes) must equal captured
  length (bytes)." Each rule card shows status, author, requirement, and the
  PDUs it applies to. The JSON sits behind **Show JSON**. The **Rules** page
  filters by use case and status and has a search box.
- **D34. Readable packet tables.** Packet tables use Dash AG Grid, themed to
  match the app, with readable column names. Each use case lists the fields
  that matter for it, and the grid shows only those by default, with a
  **Show all fields** toggle. Tables never hint at where a planted fault is.
  The grid uses AG Grid's Theming API (Quartz), with its `--ag-*` parameters
  mapped onto the app's color tokens in `frontend/src/styles.css`. Dash AG
  Grid bundles its scripts, and the grid never loads Google Fonts.
- **D35. The product name.** The product is called "Janett AI", with no
  "DIS conformance" tagline.

### Slice 4: IPv6 as a second protocol

The notebook's own example becomes a set of Janett AI use cases, checked in
both modes, with a hello world for each.

- **D36. Protocols.** Captures, requirements, and rules each carry a
  `protocol`, `dis` or `ipv6`, which defaults to `dis`. A rule's fields must
  belong to its protocol's record fields. A field name that both protocols
  use, such as `src`, has the same type in both.
- **D37. IPv6 use cases.** Group 8, "IPv6 header and addresses", holds five
  use cases from RFC 8200 and RFC 4291:
  - IP6.1: the version is 6.
  - IP6.2: field widths. Traffic class is 0–255, flow label is below 2^20,
    and hop limit is 0–255.
  - IP6.3: the source address is not multicast.
  - IP6.4: the payload length equals the payload bytes captured.
  - IP6.5: the last next-header value matches the upper-layer protocol.
- **D38. IPv6 records.** One record per IPv6 packet, from a pcap
  (ethertype `0x86DD`, any upper layer) or a CSV in the notebook's format.
  A record holds the base header, ports, ICMPv6 type and code, and derived
  fields: `src_is_multicast`, `final_next_header` after the extension-header
  chain, and `upper_protocol`. From a pcap, `upper_protocol` is inferred from
  the payload: the claimed protocol wins when the bytes fit it, and other
  shapes are tried only when they don't. When the frame was cut short by the
  capture's snap length, `captured_payload_length` and `upper_protocol` are
  empty. A fragment of a larger datagram has an empty `upper_protocol`, and a
  later fragment has no ports or ICMPv6 type.
- **D39. Two input formats.** Generated pcaps plant faults like the DIS
  generator. An uploaded CSV uses the notebook's columns and aliases. A field
  width can't overflow on the wire, so IP6.2's hello world is a CSV. The
  notebook's 10-packet demo ships as a labeled CSV hello world, "Notebook
  example".
- **D40. Labels as ground truth.** A CSV's `Compliance_Truth` column is the
  ground truth: 0 is noncompliant, 1 is compliant, and empty is unlabeled.
  Labels don't name a use case, so a labeled capture scores at the packet
  level, under one row, "All IPv6 checks". Unlabeled packets are left out of
  the score. A guided check still covers one use case, so it can find only
  that use case's packets. The wizard's use case step, every labeled score,
  and the Compare sentence say so. Manual review on a labeled capture can
  flag a packet under any IPv6 use case.
- **D41. Not evaluated.** A record in a rule's scope that lacks a field the
  rule reads is "not evaluated", never a pass. Verdicts count these records,
  and a verdict that checked nothing but skipped some has the outcome
  `not_evaluated`. This applies to DIS and IPv6.
- **D42. Derived fields, not new operators.** The multicast check reads the
  derived `src_is_multicast` field with `eq`. The rule language stays as it
  is.
- **D43. RFC text ships.** RFC 8200 and RFC 4291 ship in the package, since
  RFCs may be copied. The agent's `search_spec` searches the corpus that
  matches the capture's protocol. A new skill, `ipv6-header-check`, covers
  IP6.1 to IP6.5, and approved seed rules cover each use case.
- **D44. Protocol switch.** **Home** has a **DIS / IPv6** switch, with IPv6
  hello-world cards in the same layout. The wizard, **Captures**, **Manual
  review**, **AI analysis**, **Compare**, and **Rules** show the protocol and
  filter by it.
- **D45. Delivery.** Slice 4 runs like slice 3: a plan, subagents in a
  separate worktree, a preview stack on port 18050 over Tailscale, and a
  browser walkthrough before merging.
- **D46. Sectioned packet views.** Packets read as protocol sections, never
  as one flat row. The grid groups its columns under collapsible section
  headers. Clicking a packet opens an inspector, a popup since D81, of
  collapsible sections, each with its decoded fields and its own bytes in hex. DIS
  sections are Capture, PDU header, and PDU body. The body fully decodes the
  Entity State PDU (entity ID, force, entity type, marking, location,
  orientation, and velocity) for display only. IPv6 sections are Capture,
  IPv6 header, Extension headers, Upper layer, and Derived. The inspector
  opens from **Manual review** and from packet numbers in **AI analysis**
  findings and in **Compare**. Like the tables (D34), it never hints at a
  planted fault.

### Slice 5: observer, controller, and citations

Slice 5 brings the notebook's two AI roles and its strict citations into the
app, and adds local vector search over the specifications.

- **D47. Three roles.** An agent run has a controller, an observer, and a
  critic. The **controller** is the slice 2 agent loop: it plans, searches the
  spec, proposes rules, trial-runs them, and reports findings. After each
  round it makes one decision: accept, revise the rule, re-run the observer,
  or stop, always with a reason. The **observer** reviews packets one at a
  time against the rules the controller trial-ran and the spec passages that
  search returns. The **critic** challenges or upholds each observation on a
  flagged packet and each dispute, and a challenged observation gets one
  revision.
- **D48. The observer explains, code decides.** The observer agrees with a
  rule's verdict on a packet, or disputes it. A dispute with a verified
  citation marks that packet's verdict **Disputed**. It never changes a
  verdict, a finding, or a score. The controller answers disputes in its
  decision, for example by revising the rule.
- **D49. Budgets.** The observer reviews at most 8 packets per round by
  default, 0 to 50, set on the run form. Flagged packets come first, then
  evenly spaced packets that passed. The controller runs 1 round by default
  and at most 3. A decision other than accept or stop starts a new round
  while rounds remain. A run's time limit is 15 minutes.
  *Amended 2026-11-17 (Q33):* the run form no longer sets rounds. Rounds are
  automatic: a run ends after one round unless the observer disputes a
  verdict with a verified citation, which marks it **Disputed** (D48). Only
  then does a decision to revise the rule or re-run the observer start
  another round, up to `MAX_ROUNDS`, which is 3. Without such a dispute,
  that decision ends the run, and its reason says so. Each later round
  records why it runs and the disputes that triggered it. The API still
  accepts `rounds` from older clients and ignores it.
- **D50. The critic's model.** The critic uses a different local model
  family from the controller and observer by default: `qwen3.6` criticizes
  Ornith, and Ornith 35B criticizes any other model. The run form can pick
  another critic or none. *Amended 2026-11-18 (D82):* Ornith 9B criticizes
  the Ornith 35B models.
- **D51. Strict citations.** A citation names a passage of the spec and an
  exact quote. Code checks that the quote appears in that passage, ignoring
  differences in whitespace. A citation is **verified** when the quote is
  found, **unverified** when the source isn't indexed, and **invalid** when
  the quote isn't there. `propose_rule` rejects a rule without a verified
  citation while the protocol's spec is indexed. An observation with no
  verified citation, or naming a field the packet lacks, is **unsupported**.
- **D52. Inconclusive findings.** A finding is **inconclusive** when its
  rule has no verified citation. Its reason says why, such as "Quote not
  found in RFC 8200 §3". The score counts an inconclusive finding's packets
  as neither found nor missed, and shows them as their own count beside "not
  evaluated" on **AI analysis**, **Compare**, and **Home**.
- **D53. Seed rule citations.** Every seed rule cites its source. IPv6 seed
  rules store the RFC quote in git. DIS seed rules store only a location, the
  page and the passage number, because the standard's text can't enter git.
  The app reads the quote from the mounted PDF. Without the PDF, the citation
  is unverified and its chip reads "Quote needs the DIS spec".
- **D54. Passages and hybrid search.** The specs are split into passages of
  about one paragraph, at most 800 characters, each with its section or page
  and its character offsets. Search combines keyword search (FTS5) and vector
  search (`sqlite-vec`) over the same passages with reciprocal rank fusion.
  Both indexes live in the app's SQLite file. Without embeddings, search
  falls back to keywords alone. *Amended in slice 6 by D61:* Postgres
  full-text search and `pgvector` replace FTS5 and `sqlite-vec`.
- **D55. Local embeddings.** Ollama's `bge-m3` embeds the passages by
  default. `JANETT_EMBED_MODEL` selects another model, such as
  `nomic-embed-text`. The index stores the model's name, so a new model
  rebuilds the index instead of mixing vectors. Embedding runs in the
  background at startup, and only from the bundled RFCs and the mounted PDF,
  so no licensed text enters git or the image.
- **D56. Showing roles and citations.** **AI analysis** shows a
  **Controller** lane, with each round's steps and its decision and reason,
  and an **Observer** lane, with one card per packet: the verdict, the
  observer's assessment, its citations, and the critic's exchange. Each
  citation is a chip. Clicking it opens a popup (D81) with the whole RFC
  section or DIS page and the quote highlighted. The chips appear on **AI
  analysis**, **Rules**, and **Compare**.
- **D57. Delivery.** Slice 5 runs like slice 4: a plan, subagents in a
  separate worktree, a preview stack on port 18050 with the DIS PDF mounted,
  and a browser walkthrough before merging.

### Slice 6: Postgres, RAG Knowledge, manual verdicts, and the AI Enabler

Slice 6 moves storage to janett-ai's own Postgres with `pgvector`, imports
dis-janett's standard requirements as RAG Knowledge, adds pass and fail to
manual review, and makes the app follow the AI Enabler architecture diagram
(`requirements/architecture.png`). It's built in this order: storage, import,
manual verdicts, naming, and the architecture view.

#### Storage

- **D58. janett-ai's own Postgres.** A third Compose service, `db`, runs the
  `supabase/postgres` image, pinned to `17.11.0.006`, the version dis-janett
  runs. It's Postgres 17 with `pgvector`, not the rest of Supabase. It sits on
  the Compose network with no published port, and its data lives on its own
  named volume. Supabase Studio is an optional Compose profile, `studio`,
  bound to `127.0.0.1`.
- **D59. Everything moves.** All tables move to Postgres, and SQLite,
  FTS5, and `sqlite-vec` leave the code. The API reaches the database through
  `JANETT_DATABASE_URL` with `psycopg` 3. Numbered SQL migrations in the
  package run at API startup and are recorded in a `schema_migrations` table.
- **D60. Existing data.** A one-time command, `janett migrate-sqlite`, copies
  captures, rules, runs, verdicts, explanations, manual reviews, agent runs
  and steps, critiques, and skills from the SQLite file into Postgres, keeping
  their IDs. It refuses to run into a database that already holds data. The
  SQLite file stays on the volume as a backup. The spec index isn't copied;
  it's rebuilt.
- **D61. Search.** Passages get a generated `tsvector` with a GIN index and
  an `embedding vector(1024)` with an HNSW index on cosine distance, as
  dis-janett does. Reciprocal rank fusion and `bge-m3` stay as in D54 and
  D55. Every vector row stores the name of the model that made it.
- **D62. Tests.** `uv run pytest` starts one `supabase/postgres` container per
  test session through `testcontainers`, and each test gets a fresh schema.
  Nothing has to be started first, but Docker must be running.

#### RAG Knowledge

- **D63. Importing the standard requirements.**
  `scripts/import-standard-requirements.sh` runs an export query inside
  dis-janett's database container and pipes JSON lines into
  `janett import-requirements` in the `api` container. The text never
  touches disk outside janett-ai's database volume, and it never enters git
  or the image. The import skips the 18 duplicates, which leaves 942. Each
  keeps its ID (such as `1278.1-2012 §4.6.3 R10`), revision, text, context,
  level (shall, should, may), dis-janett status, PDU types, fields in
  dis-janett's names, and not-checkable flag. Running it again updates rows
  by ID and revision. janett-ai doesn't depend on dis-janett after the
  import.
- **D64. Embeddings.** janett-ai embeds the imported requirements itself
  with `bge-m3`, in the background, like the passages. It doesn't copy
  dis-janett's vectors.
- **D65. What they're for.** The imported requirements are reference
  material, called **standard requirements**. They appear on the **RAG
  Knowledge** page beside the spec passages, searchable and filterable by
  level and status. The agent gets a `search_requirements` tool. They come
  from the DIS standard, so only DIS runs get the tool and the BAU evidence
  from them. A standard requirement can't be checked on its own. Promoting one into a checkable
  requirement, by mapping its fields to janett-ai's, is a later slice.
- **D66. Related standard requirements.** Each requirement (use case) shows
  its five closest standard requirements by vector similarity, on its card
  and in the agent's brief. They're computed on request, not stored. IPv6
  requirements have none, so their cards and briefs show no such section.

#### Manual verdicts

- **D67. Pass, fail, or not reviewed.** Every packet in a manual review is
  **Pass**, **Fail**, or **Not reviewed**, the default. You select packets
  and choose **Pass** or **Fail**. The grid gains a **Verdict** column.
- **D68. Reasons.** A fail can't be added without a reason: free text, plus
  an optional **Field** picker that lists the requirement's fields. A pass
  takes an optional note.
- **D69. Scoring.** Fails are scored against the planted faults as flags
  were. A pass counts as correct when the packet has no planted fault.
  **Compare** shows your reason beside the agent's for the same packet.
  Existing flags become fails, with the note as the reason, or "No reason
  recorded" when the note is empty.

#### The AI Enabler

- **D70. The diagram's names.** The app uses the names in
  `requirements/architecture.png`, with its capitalization exactly:
  - **AI Enabler** replaces "AI analysis".
  - **Observer:** **Monitoring**, **RAG Knowledge**, and **Behavioral
    Analysis Unit (BAU)**, which is the slice 5 observer.
  - **Controller:** **Planning**, which is the slice 5 controller,
    **Policies**, which holds the skills and the approved rules, and
    **Execution**, which runs rules as code.
  - The critic is shown as **Policy check** under **BAU**, because it
    reviews observations after Execution.

  Code identifiers such as `observe` and `decide` stay, so stored runs still
  read correctly.
- **D71. Sidebar.** A **JANETT Module** heading sits above Home, New check,
  Captures, Manual review, and Compare. An **AI Enabler** heading sits above
  **AI Enabler**, **RAG Knowledge**, and **Policies**. **Policies** merges the
  Skills and Rules pages into one page with **Skills** and **Rules** tabs.
- **D72. The run follows the diagram.** Each round of an agent run is the
  diagram's loop: **Monitoring** summarizes the capture, **RAG Knowledge**
  retrieves passages and standard requirements, **BAU** states what it
  expects to see, **Planning** drafts rules from that brief, **Policies**
  checks each one in code before it runs (the skill's allowed rule kinds and
  fields, and a verified citation), **Execution** runs them, and
  **BAU** reviews the verdicts. The Controller then decides to accept,
  revise, re-run the observer, or stop, as in D47. This adds about one model
  call per round. D47's roles, D48's limits, and D49's budgets still hold.
  *Amended 2026-11-17 (Q33):* the loop repeats only when **BAU** disputes a
  verdict with a verified citation (D49). A `revise_rule` round runs the
  whole loop again, from **Monitoring**. A `rerun_observer` round skips the
  pre-planning phase and runs only **BAU**'s reviews.
- **D73. Component tags.** Every agent step stores its component. Older
  runs get one from their step kind, so they still draw.
- **D74. The architecture view.** A new `ArchitectureCanvas` component draws
  the diagram on the AI Enabler run page and on Home, in place of the
  slice 3 row of stages. A **JANETT Module** box on the left lists all six
  services. The four janett-ai doesn't build (Data Management Service, Data
  Logger Service, Event Alert Service, and Inter Protocol Transformation
  Service) are greyed and tagged **Not built**. The dashed **Observer** and
  **Controller** boxes hold their three components, linked as in the
  diagram. During a run, the active component glows and a beam runs along
  the arrow it came from. Each finished component shows a count, such as
  "RAG Knowledge · 6 lookups". Selecting a component filters the step list
  to its steps.
- **D75. The diagram in the repo.** `requirements/architecture.png` is
  committed. `docs/architecture/ai-enabler.md` is its Mermaid version, with
  all six JANETT Module services and the four not built marked so.
  `containers.md` gains the `db` service, and `data-model.md` follows the new
  schema.
- **D76. Delivery.** One plan, one `/codex-review` round on the plan (`docs/superpowers/plans/2026-11-17-slice-6-codex-plan.md`), then
  subagents in a worktree. A preview stack on port 18050 runs with its own
  project, image, and database volume, and the DIS PDF mounted. A browser
  walkthrough comes before the merge, which happens only when you ask.
- **D77. The clause checklist (Q37).** BAU's pre-planning answer starts
  with the requirement split into numbered clauses (`C1:`, `C2:`, at most six,
  160 characters each), keeping exact values such as a version number. The
  brief lists them for Planning. While a round has a checklist, `finish` is
  refused until each clause names a rule proposed and trial-run in this run,
  or gives a reason no rule can check it; the refusal names the uncovered
  clauses. The system prompt says the target requirement's own text wins over
  the standard's wording. A round whose BAU gives no clauses has no checklist,
  so a failed BAU never blocks `finish`.
- **D78. A failing rule is never dropped (Q38).** In a round with a clause
  checklist, each rule whose latest trial failed but that `finish` doesn't
  report becomes an inconclusive finding, whether or not a clause names it.
  The finding keeps the failing packets; when a clause entry names the rule,
  its reason holds the model's own explanation, so the reviewer decides a
  conflict between the requirement and the standard. A checklist round that
  stops at a limit before `finish` keeps its failing rules the same way.
  Inconclusive findings count toward no score.
- **D79. The context budget (Q39).** Ornith 35B's window is 8,192 tokens,
  and Ollama silently drops the oldest messages when a run outgrows it, which
  lost the brief and its clause checklist. The loop now keeps the start
  message whole and holds the rest of the history to 8,000 characters. Each
  tool result stays valid JSON within 1,500 characters, or 3,000 for the
  search tools, with a `cut` note: lists lose whole items first, so every
  passage shown stays whole and quotable, and only then are texts cut at a
  word boundary. When the history is over budget, the oldest large results
  become a one-line stub, then the oldest assistant texts are cut to 300
  characters. The latest two results, and the short ones that hold rule IDs
  and trial outcomes, stay whole. A model step records how many messages it
  trimmed. After a tool call that isn't valid JSON, the nudge says so and
  asks for one call with short strings, and a clause reason is described as
  at most 150 characters. A model with a larger window gets a larger history
  budget: four characters per token, less 24,000 for the fixed parts, up to
  60,000. The model list offers `ornith-1.5:35b-32k`, which the GPU gate
  admits since its calibration on 2026-11-18.
- **D80. One model swap per phase (Q40).** The GPU gate holds one big model
  at a time, and a swap costs about 35 seconds. The observer used to alternate
  with its critic packet by packet, about 16 swaps a run. Now a round's review
  runs in three batches: the observer reviews every packet, the critic reviews
  every observation it checks, and the observer revises the challenged ones.
  With a critic, the observations are recorded together, in packet order, when
  the review ends or halts; without one, each is recorded as it's made.
- **D81. Popups instead of side panels.** The packet inspector, on Manual
  review, Compare, and AI Enabler, and the citation panel, on Rules, Compare,
  and AI Enabler, open as popups: a `Dialog` component in `janett_ui`, built on
  the Radix dialog, which traps the focus, closes on Esc, and fills the screen
  on a phone. On Manual review, a click on a row opens the popup, and only the
  checkbox selects a row. The popup holds the verdict inputs pinned under the
  packet: the packet's current verdict with **Remove**, **Mark as** on a labeled
  capture, the reason, **Field**, **Pass**, and **Fail**. A click on a field
  name picks the field. A verdict replaces the packet's earlier one for the
  requirement, shows in the table at once, and moves the popup to the next row,
  with the reason and field cleared. **Previous**, **Next**, and the arrow keys
  follow the table's order after sorting and filtering, and the arrow keys do
  nothing while the focus is in a text box or a dropdown. Bulk marking under the
  table stays. On Compare and AI Enabler the popup is read-only.
- **D82. A small critic (Q42).** Each time a big model takes the GPU, the
  gate rests it for 60 seconds, so a Qwen critic cost a run two swaps, about
  130 of its 233 seconds. `ornith-1.5:9b` is a small-lane model that the gate
  runs beside a big model, so it's the automatic critic for the Ornith 35B
  models. It's a smaller model of the same family, so the check is less
  independent than Qwen's. Calibrating a small model of another family as the
  critic comes later, in a maintenance window. The observer still reviews 8
  packets (Q43).
- **D83. The critic stays loaded, and says when it can't check (Q44, Q45).**
  The gate won't load a model while the GPU is at 65 °C or hotter, and the
  controller heats it past that, so a critic loaded only when its turn came was
  refused. A small-lane critic now loads when the run starts and gets a request
  that generates nothing every 15 seconds, so the gate keeps it loaded and it
  answers under the gate's 75 °C limit for a loaded model. A big-model critic is
  never kept loaded, since that would make the gate swap models. When the
  critic can't check an observation, the observation keeps the reason, and its
  card shows **Policy check unavailable** with it, such as the gate's "too hot
  to load a model".
- **D84. Small models, and runs that stop stalling (Q1–Q3, Q7).** A run with
  thinking on stopped at the 300-second Planning limit after its model spent
  10 turns in a row thinking, with no text and no tool call. A turn like that
  now gets one reminder, and 2 in a row stop the run with "The model stopped
  calling tools." **Show thinking** starts off for every run, even after a run
  that used it, and says that it's slower and can stall small models.
  `ornith-1.5:9b` observes every Ollama run, whatever model runs Planning: the
  GPU gate runs it beside a big model, and its 8K window fits one packet's
  review. It is kept loaded like the critic (D83), and warmed once when it is
  the critic too. Planning stays on the chosen model, since it needs the 32K
  window. Each run stores its `observer_model`. The time limits stay at 300
  seconds for Planning and 900 for the run.
- **D85. A style skill for every role (Q4, Q5).** A skill has a `kind`:
  `protocol`, the default, briefs Planning on the requirements it covers;
  `style` says how every role writes, and covers no requirements and offers no
  tools. Its body is at most 800 characters, since every system prompt carries
  it within the 9B model's 8K window. The built-in `concise-writing` skill
  distills the Google developer documentation style guide. BAU, Planning, the
  observer, the critic, and the controller all read the newest approved style
  skill. It is versioned and approved on **Policies**, like any skill, and each
  run stores its `style_name` and `style_version`.
- **D86. Prose limits (Q6).** The tool schemas set a `maxLength` on prose: 400
  characters for the `finish` summary, 300 for a finding's explanation and an
  observation's explanation, and 200 for a critique's or a decision's reason.
  Longer text is cut at the last sentence end that fits, or at a word with "…"
  when no sentence fits. Quotes are never cut, because a citation must match its
  passage exactly.
- **D87. The lanes follow the architecture.** The canvas groups Monitoring,
  RAG Knowledge, and BAU as the observer, and Planning, Policies, and Execution
  as the controller, but the page showed the pre-planning brief in the
  controller lane, so the observer's first analysis read as the controller's.
  The **Observer** lane now comes first. For each round, it shows the brief
  (each Monitoring, RAG Knowledge, or BAU step before the round's first model
  turn), then the packet reviews. The **Controller** lane keeps Planning's own
  turns and searches, Policies, Execution, and the decisions. The lane comes
  from the step, not its stored role, so earlier runs split the same way. The
  stored roles don't change.
- **D88. Small-model calls wait out the gate's refusals.** On 2026-11-17 and
  18 the agentic-os gate refused 20 `bge-m3` embeddings and `ornith-1.5:9b`
  calls with 503 "too hot to load a model", each within a few minutes of a
  big-model turn warming the GPU, and search fell back to keywords. The
  embedder and small-lane chat now retry a 503: they wait the full
  `Retry-After` (5 seconds when it is missing) plus up to 20 percent, at most
  three attempts, within 90 seconds of the first. Big-model chat does not
  retry. The gate also keeps small models loaded for 10 minutes now, so most
  of these calls are reuses it admits up to 75 °C (agentic-os,
  `docs/superpowers/reviews/2026-11-19-small-lane-heat-PLAN.md`).
- **D89. One script installs everything.** `scripts/install.sh` (Linux and
  macOS) and `scripts/install.ps1` (Windows) install Docker and Ollama when
  they're missing, for people who have never used either. The repository stays
  private, so people clone it first. The scripts ask once before they install
  software, and never accept Docker's terms for anyone. On Linux, they install
  software only on Ubuntu and Debian, and ask before they add a person to the
  `docker` group or make Ollama listen on the Docker bridge. That prompt says
  that a local network neighbor could route to the bridge address without a
  firewall; the script doesn't change firewall rules. On macOS, the script
  checks Docker's signature before it runs Docker's installer as root. The
  scripts suggest a tier from RAM: full at 48 GB, small at 16 GB, and otherwise `demo`, the
  scripted demo with the `hash` embedder, which needs no Ollama. Running a
  script again continues an install or switches the tier, and keeps the
  secrets in `.env`.

## Out of scope for v1

- Live UDP capture.
- IPv6 checks beyond the base header and source address, such as extension
  header chains, neighbor discovery, and forwarding behavior.
- DIS carried over IPv6.
- Group 5 enumeration checks.
- Sandboxed check scripts.
- An observer that changes verdicts. The observer only explains and
  disputes.
- PDF reports.
- Checking a standard requirement on its own, before it's promoted.
- Hosted Supabase, and Supabase's Auth, REST, Storage, and Kong services.
- User accounts.
- Air-gapped deployment.
- Reading JANETT result files.
