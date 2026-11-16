# janett-ai design

Status: accepted, 2026-11-16. Decisions come from a four-round design review
with Marty.

## Goal

Build a small conformance workbench that analyzes Distributed Interactive
Simulation (DIS, IEEE 1278.1-2012) network captures against a defined set of
use cases, and that demos well.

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
  not its protocol.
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

- **D11. One provider interface.** Claude is the default. OpenAI and local
  Ollama are configuration options. janett-ai contains no gpu-gate code. Once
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

## Out of scope for v1

- Live UDP capture.
- IPv6 analysis.
- Group 5 enumeration checks.
- Sandboxed check scripts.
- PDF reports.
- User accounts.
- Air-gapped deployment.
- Reading JANETT result files.
