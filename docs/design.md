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
  *Amended 2026-11-17:* the default is `ornith-1.5:35b-32k`, the same weights
  with a 32,768-token context, because the base Modelfile's 8,192 tokens cut off
  long agent runs.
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
- **D24. Agent limits and local first.** Each agent run is capped at 15 steps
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
  headers. Clicking a packet opens an inspector: a side panel of collapsible
  sections, each with its decoded fields and its own bytes in hex. DIS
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
- **D50. The critic's model.** The critic uses a different local model
  family from the controller and observer by default: `qwen3.6` criticizes
  Ornith, and Ornith 35B criticizes any other model. The run form can pick
  another critic or none.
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
  falls back to keywords alone.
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
  citation is a chip. Clicking it opens a side panel with the whole RFC
  section or DIS page and the quote highlighted. The chips appear on **AI
  analysis**, **Rules**, and **Compare**.
- **D57. Delivery.** Slice 5 runs like slice 4: a plan, subagents in a
  separate worktree, a preview stack on port 18050 with the DIS PDF mounted,
  and a browser walkthrough before merging.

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
- User accounts.
- Air-gapped deployment.
- Reading JANETT result files.
