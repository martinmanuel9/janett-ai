# Slice 2: manual and intelligent modes implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show each group 1 and group 2 use case two ways on the same
capture: a person reviewing packets by hand, and a local LLM agent guided by
a managed skill. A **Compare** screen scores both against the planted faults.

**Architecture:** `janett_ai.core` gains a shared scorer, skills, a
provider-neutral chat interface, agent tools, and an agent loop. The API
runs agent runs in a background thread and stores each step. The Dash UI
gains four screens, each in its own module.

**Tech Stack:** Python 3.12, uv, pytest, ruff, pydantic 2, FastAPI, Dash with
`dash_table`, httpx (Ollama native API), anthropic, PyYAML (skill
frontmatter), SQLite.

**Spec:** `docs/design.md`: decisions D19–D24, and the slice 2 amendments to
D7 and D11.

## Global constraints

- Default model: `ornith-1.5:35b` on local Ollama; second choice
  `ornith-1.5:9b`. Claude (`claude-sonnet-5-5`) is offered only when
  `ANTHROPIC_API_KEY` is set (D11).
- Ollama's native chat API is `POST {JANETT_OLLAMA_HOST}/api/chat` with
  `"stream": false`, `"think": <bool>`, and `tools` in OpenAI function format.
  Default `JANETT_OLLAMA_HOST` is `http://host.docker.internal:11434`.
- Agent limits: 15 model steps and 300 seconds per run. The agent may call
  only the tools its skill lists. Only `propose_rule` writes to the database,
  and only drafts (D24).
- At most one agent run is `running` at a time. Starting another returns 409.
- The agent never runs code. It proposes declarative rules (D6). Trial
  results are provisional and are never stored as verdicts (D7 amendment).
- A finding's packets come from a failing trial run, never from the model's
  text.
- Agent run statuses: `running`, `done`, `failed`, `stopped`.
- Skill and rule lifecycle: `draft → reviewed → approved → retired`. Only
  approved skills run. Approved and retired versions are immutable.
- Built-in skills ship in the package at `src/janett_ai/skills/<name>/SKILL.md`
  and load through `importlib.resources`.
- No framework for the agent loop: no LangGraph, no Claude Agent SDK (D20).
- `janett_ai.core` has no web imports. Only `janett_ai/llm.py` imports
  vendor SDKs or calls Ollama.
- Prose, UI text, error messages, and docstrings follow the Google developer
  documentation style.
- Conventional commits; each commit ends with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review focus

1. The model sends malformed tool calls: an unknown tool, a tool the skill
   doesn't allow, arguments as a JSON string, or arguments that aren't JSON.
   Expected: the loop returns an error result to the model and keeps going.
   It never crashes the run. Tested in Task 6.
2. Ollama is down or the model isn't pulled. Expected: the run ends `failed`
   with a readable error that the **AI analysis** screen shows. Tested in
   Tasks 4 and 7.
3. The API restarts while a run is `running`. Expected: at startup, that run
   becomes `failed` with "interrupted by a restart", so the one-run limit
   doesn't block forever. Tested in Task 7.
4. A capture with no planted faults (an uploaded pcap). Expected: scores
   show "no ground truth", not 0 %. Tested in Tasks 1 and 11.
5. A manual flag that names a packet index outside the capture, or an
   unknown requirement. Expected: 422 with a message. Tested in Task 2.

---

## File structure

| Path | Responsibility |
|---|---|
| `src/janett_ai/core/score.py` | `Finding`, the shared scorer, precision and recall |
| `src/janett_ai/core/skills.py` | `Skill` model, parse and render `SKILL.md`, load built-ins |
| `src/janett_ai/skills/*/SKILL.md` | The two built-in skills |
| `src/janett_ai/core/provider.py` | Adds the chat types and `FakeChatProvider` |
| `src/janett_ai/llm.py` | Adds `OllamaChat`, `AnthropicChat`, `available_models`, `chat_provider` |
| `src/janett_ai/core/agent/tools.py` | `AgentContext`, tool specs, `call_tool` |
| `src/janett_ai/core/agent/loop.py` | `system_prompt`, `run_agent`, `AgentResult` |
| `src/janett_ai/core/store.py` | Manual reviews, skills, agent runs and steps |
| `src/janett_ai/api/app.py` | New routes |
| `src/janett_ai/ui/common.py` | Shared styles, `error_alert`, `_guarded` (moved from `app.py`) |
| `src/janett_ai/ui/manual.py`, `agent.py`, `compare.py`, `skills.py` | One screen each: `layout()` and `register(app, client)` |
| `src/janett_ai/ui/app.py` | Tabs and wiring; the **Results** tab moves into **Compare** |

---

### Task 1: Shared scorer

**Files:**
- Modify: `src/janett_ai/core/score.py`
- Test: `tests/core/test_score.py`

**Interfaces:**
- Produces:
  - `class Finding(BaseModel)`: `requirement: str`, `packets: list[int]`
    (at least one), `note: str = ""`, `rule_id: str | None = None`,
    `rule_version: int | None = None`. Manual flags and agent findings both
    use it.
  - `RequirementScore` gains `precision: float | None` and
    `recall: float | None`.
  - `score_findings(findings: list[Finding], planted: list[PlantedFault] | None) -> list[RequirementScore] | None`.
    Returns `None` when `planted` is `None` (no ground truth).
  - `score(verdicts, rules, planted)` keeps its signature and delegates to
    the same row builder.

- [ ] **Step 1: Write the failing tests**

```python
def test_precision_and_recall():
    planted = [PlantedFault(fault="bad_length", requirement="UC1.4", packets=[3, 4])]
    rows = score_findings([Finding(requirement="UC1.4", packets=[3, 9])], planted)
    assert rows == [RequirementScore(requirement="UC1.4", planted=2, detected=1, false_alarms=1,
                                     precision=0.5, recall=0.5)]

def test_no_flags_means_no_precision():
    planted = [PlantedFault(fault="bad_length", requirement="UC1.4", packets=[3])]
    assert score_findings([], planted)[0].precision is None
    assert score_findings([], planted)[0].recall == 0.0

def test_false_alarm_only_requirement_has_no_recall():
    rows = score_findings([Finding(requirement="UC1.2", packets=[1])], [])
    assert rows[0].recall is None and rows[0].precision == 0.0

def test_no_ground_truth_returns_none():
    assert score_findings([Finding(requirement="UC1.2", packets=[1])], None) is None

def test_finding_needs_a_packet():
    with pytest.raises(ValidationError):
        Finding(requirement="UC1.2", packets=[])
```

Existing `score` tests must still pass with the two new fields.

- [ ] **Step 2: Run them and confirm they fail.** Run
  `uv run pytest tests/core/test_score.py -v`. Expected: ImportError for
  `Finding`.
- [ ] **Step 3: Implement.** Precision is `detected / (detected + false_alarms)`,
  `None` when that sum is 0. Recall is `detected / planted`, `None` when
  `planted` is 0.
- [ ] **Step 4: Run `uv run pytest` and confirm everything passes.**
- [ ] **Step 5: Commit** `feat: score findings with precision and recall`.

---

### Task 2: Manual reviews in the store and API

**Files:**
- Modify: `src/janett_ai/core/store.py`, `src/janett_ai/api/app.py`
- Test: `tests/core/test_store.py`, `tests/api/test_app.py`

**Interfaces:**
- Consumes: `Finding`, `score_findings` (Task 1).
- Produces:
  - Tables `manual_reviews (id, capture_id, seconds, submitted DEFAULT CURRENT_TIMESTAMP)`
    and `manual_flags (id, review_id, requirement, packets JSON, note)`.
  - `Store.add_manual_review(capture_id: int, seconds: int, flags: list[Finding]) -> int`
  - `Store.manual_review(review_id: int) -> dict` with keys `id`,
    `capture_id`, `seconds`, `submitted`, and `flags` (a list of `Finding`).
    Raises `KeyError` when the review is missing, as `Store.capture` does.
  - `Store.manual_reviews(capture_id: int | None = None) -> list[dict]`,
    newest first, each with `flag_count` and without `flags`.
  - `GET /captures/{id}/packets` returns
    `{"rows": [record, ...], "non_dis": int, "truncated": bool}`. Rows are
    the capture's DIS records in order, capped at 5000.
  - `POST /captures/{id}/manual-reviews` takes
    `{"seconds": int >= 0, "flags": [Finding]}` and returns the stored review
    plus `"score"`.
  - `GET /manual-reviews/{id}` returns the review plus `"score"`
    (`score_findings(flags, planted)` as dicts, or `null` with no ground truth).
  - `GET /captures/{id}/manual-reviews` returns `Store.manual_reviews(id)`.

- [ ] **Step 1: Write the failing tests.**
  - `test_manual_review_round_trip` (store): add a review with two flags,
    read it back, and check that the flags are equal and `flag_count == 2`
    in the list.
  - `test_packets_lists_dis_records` (API): generate a capture, then GET
    packets. Check that `rows[0]["index"] == 0`, that every row has the
    `FIELDS` keys, and that `truncated` is false.
  - `test_manual_review_is_scored`: generate a capture with
    `["bad_length"]`, read the planted packets from the store, then POST one
    flag with exactly those packets for `UC1.4`. Expect `score` to have
    `recall == 1.0` and `precision == 1.0`.
  - `test_manual_review_rejects_unknown_packet`: a flag with packet index
    `10**6` returns 422, and the detail names the index.
  - `test_manual_review_rejects_unknown_requirement`: `"UC9.9"` returns 422.
  - `test_manual_review_without_ground_truth`: upload a capture (no planted
    faults), POST a flag, and expect `score is None`.
  - `test_manual_review_missing_capture`: returns 404.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.** Validate packet indexes against the record
  indexes of the capture's DIS records, not against the datagram count.
- [ ] **Step 4: Run `uv run pytest` and confirm everything passes.**
- [ ] **Step 5: Commit** `feat: store and score manual reviews`.

---

### Task 3: Skills: format, built-ins, store, and API

**Files:**
- Create: `src/janett_ai/core/skills.py`,
  `src/janett_ai/skills/header-identification/SKILL.md`,
  `src/janett_ai/skills/unique-identification/SKILL.md`
- Modify: `pyproject.toml` (add `pyyaml`; make sure the package data
  includes `skills/**/SKILL.md`), `src/janett_ai/core/store.py`,
  `src/janett_ai/api/app.py`
- Test: `tests/core/test_skills.py`, `tests/core/test_store.py`,
  `tests/api/test_app.py`

**Interfaces:**
- Produces:
  - `AGENT_TOOLS: tuple[str, ...] = ("list_requirements", "capture_summary", "query_packets", "search_spec", "propose_rule", "trial_run", "finish")`
    in `core/skills.py`. Task 5 imports it as the source of tool names.
  - `class Skill(BaseModel)`: `name` (matching `^[a-z0-9-]+$`),
    `description`, `covers: list[str]`, `tools: list[str]`,
    `rule_kinds: list[Literal["field", "cross_field", "uniqueness"]]`, and
    `body: str`. Validators reject an unknown requirement ID in `covers`, an
    unknown tool in `tools`, a missing `finish` in `tools`, and an empty
    `covers`.
  - `parse_skill(text: str) -> Skill`: `---` YAML frontmatter, then the body.
    Raises `ValueError` with a readable message on a missing or invalid
    frontmatter block.
  - `render_skill(skill: Skill) -> str`: the inverse.
    `parse_skill(render_skill(s)) == s`.
  - `load_builtin_skills() -> list[Skill]`, sorted by name.
  - A `skills (name, version, status CHECK in the four statuses, body TEXT)`
    table, primary key `(name, version)`. The `body` column holds the full
    `SKILL.md` text.
  - `Store.add_skill(skill: Skill) -> int`: a new draft version (next
    version for that name).
  - `Store.skill(name: str, version: int) -> dict` with `name`, `version`,
    `status`, `text`, and `skill`.
  - `Store.skills() -> list[dict]`: every version, ordered by name and then
    version, without `text`.
  - `Store.set_skill_status(name, version, status) -> dict`. Transitions
    follow `_NEXT_STATUS`; anything else raises `Conflict`.
  - `Store.approved_skill_for(requirement_id: str) -> tuple[Skill, int] | None`:
    among approved skills that cover the requirement, the highest version,
    taking the first such skill by name.
  - Seeding: at startup, insert each built-in skill whose name has no row
    yet as approved version 1. This runs on every start, not only on an
    empty database, so an upgraded database gets the new skills.
  - Routes: `GET /skills`; `GET /skills/{name}/{version}`;
    `POST /skills/{name}` with body `{"text": str}`, which parses the text,
    requires the frontmatter `name` to match the path, and returns 422 on a
    parse error; `POST /skills/{name}/{version}/review|approve|retire`, with
    409 on a bad transition and 404 when missing.

Built-in skill frontmatter, exactly:

```yaml
name: header-identification
description: Checks DIS PDU headers for protocol version, exercise ID, type and family, length, and status bits (use-case group 1).
covers: [UC1.1, UC1.2, UC1.3, UC1.4, UC1.5]
tools: [list_requirements, capture_summary, query_packets, search_spec, propose_rule, trial_run, finish]
rule_kinds: [field, cross_field]
```

```yaml
name: unique-identification
description: Checks that simulation addresses and entity IDs are unique across senders (use-case group 2).
covers: [UC2.1, UC2.2]
tools: [list_requirements, capture_summary, query_packets, search_spec, propose_rule, trial_run, finish]
rule_kinds: [uniqueness, field]
```

Each body is under 60 lines and contains:
1. The method: look at the capture, propose one narrow rule, trial-run it,
   refine it if it misfires, then call `finish`.
2. Hints for each covered requirement: which record fields matter. For
   example, UC1.3 compares `protocol_family` with `expected_family`, and
   UC2.1 uses a uniqueness rule keyed on `src` with `distinct` over
   `entity_site` and `entity_app`. Check the real parameter names in
   `core/rules/model.py`.
3. One valid example rule as JSON for each rule kind the skill allows,
   checked against `RuleDraft`.
4. The instruction that every finding must name a rule it trial-ran that
   failed.

- [ ] **Step 1: Write the failing tests.**
  - `test_builtin_skills_parse`: both built-ins load, and their names
    and `covers` match the frontmatter above.
  - `test_builtin_examples_are_valid_rules`: every fenced `json` block in
    each body validates as `RuleDraft`, and its `kind` is in
    `skill.rule_kinds`.
  - `test_round_trip`: `parse_skill(render_skill(s)) == s` for each
    built-in.
  - `test_rejects_unknown_tool`, `test_rejects_unknown_requirement`,
    `test_rejects_missing_finish`, `test_rejects_missing_frontmatter`:
    each one raises `ValueError` or `ValidationError`.
  - Store: `test_builtin_skills_seeded_approved`;
    `test_skill_seed_adds_new_builtin_to_existing_db`, where you delete one
    skill's rows, reopen the store, and confirm it's back;
    `test_approved_skill_for`, where UC1.4 maps to `header-identification`
    and UC2.3 maps to `None`; and `test_skill_versions_and_lifecycle`.
  - API: `test_edit_skill_creates_draft_version`;
    `test_edit_skill_name_mismatch_is_422`; `test_approve_skill_twice_is_409`.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `uv run pytest` and confirm everything passes. Then run
  `uv build` and confirm the wheel contains both `SKILL.md` files
  (`unzip -l dist/*.whl | grep SKILL.md`).**
- [ ] **Step 5: Commit** `feat: add versioned agent skills`.

---

### Task 4: Chat providers and model choices

**Files:**
- Modify: `src/janett_ai/core/provider.py`, `src/janett_ai/llm.py`
- Test: `tests/test_llm.py`, `tests/core/test_provider.py`

**Interfaces:**
- Produces, in `core/provider.py`:
  - Frozen dataclasses: `ToolSpec(name: str, description: str, parameters: dict)`,
    `ToolCall(id: str, name: str, arguments: dict | str)`, and
    `ChatTurn(text: str, thinking: str, tool_calls: list[ToolCall])`.
  - Neutral messages, as plain dicts:
    - `{"role": "user", "content": str}`
    - `{"role": "assistant", "content": str, "tool_calls": [{"id", "name", "arguments"}]}`
    - `{"role": "tool", "tool_call_id": str, "name": str, "content": str}`
  - `class ChatProvider(Protocol)`: `name: str`;
    `chat(self, system: str, messages: list[dict], tools: list[ToolSpec], think: bool) -> ChatTurn`.
    It raises `ProviderError` on any transport or model failure.
  - `FakeChatProvider(turns: list[ChatTurn | Exception])`. It returns or
    raises the turns in order, records `calls` as
    `(system, messages_copy, [t.name for t in tools], think)`, and raises
    `ProviderError` when no turns are left.
- Produces, in `llm.py`:
  - `OllamaChat(model: str, host: str, timeout: float = 180)`, with
    `name = f"ollama:{model}"`. It posts to `{host}/api/chat`. Ollama
    returns `arguments` as an object; pass a string through unchanged. When
    Ollama omits a tool call `id`, use `f"call_{i}"`. Turn non-200
    responses, connection errors, and timeouts into `ProviderError` with a
    readable message. A 404 whose body mentions the model becomes
    `"model ornith-1.5:35b isn't available in Ollama; run: ollama pull ornith-1.5:35b"`.
  - `AnthropicChat(model: str)`, with `name = f"anthropic:{model}"` and the
    client built lazily, as `AnthropicProvider` does. Translate assistant
    `tool_calls` to `tool_use` blocks. Merge consecutive `tool` messages into
    one user message of `tool_result` blocks. Set `max_tokens=MAX_TOKENS`.
    Ignore `think` (no extended thinking in this slice).
  - `available_models(env: Mapping[str, str] = os.environ) -> list[dict]`.
    Each item is `{"id", "label", "default": bool}`, in this order:
    1. `ollama:ornith-1.5:35b`, label "Ornith 1.5 35B (local)", default.
    2. `ollama:ornith-1.5:9b`, label "Ornith 1.5 9B (local)".
    3. `anthropic:claude-sonnet-5-5`, label "Claude Sonnet 5.5 (cloud)",
       only when `env` has a non-empty `ANTHROPIC_API_KEY`.
  - `chat_provider(model_id: str, env: Mapping[str, str] = os.environ) -> ChatProvider`.
    It splits on the first `:` and uses `JANETT_OLLAMA_HOST` (default
    `http://host.docker.internal:11434`). It raises `ValueError` for any id
    not in `available_models(env)`.
  - `provider_from_env` defaults change to `JANETT_LLM=ollama` and model
    `ornith-1.5:35b` (D11 amendment). The other branches stay the same.

- [ ] **Step 1: Write the failing tests.** Use `httpx.MockTransport` for
  Ollama: give `OllamaChat` an optional `transport` parameter, used only by
  tests. Use a stub client for Anthropic, as the existing `test_llm.py`
  does.
  - `test_ollama_chat_parses_tool_calls`: the request body has
    `"stream": False`, `"think": False`, and tools in
    `{"type": "function", "function": {...}}` form, and the reply becomes
    `ChatTurn(tool_calls=[ToolCall("call_0", "capture_summary", {})])`.
  - `test_ollama_chat_sends_tool_results`: a neutral `tool` message becomes
    `{"role": "tool", "content": ..., "tool_name": ...}`.
  - `test_ollama_thinking_returned`: `message.thinking` maps to
    `ChatTurn.thinking`.
  - `test_ollama_connection_error_is_provider_error` and
    `test_ollama_missing_model_message`.
  - `test_anthropic_chat_merges_tool_results` and
    `test_anthropic_chat_reads_tool_use`.
  - `test_available_models_hides_claude_without_key` and
    `test_available_models_shows_claude_with_key`.
  - `test_chat_provider_rejects_unknown_model`.
  - `test_provider_from_env_defaults_to_ornith`.
  - `test_fake_chat_provider_runs_out` (in `tests/core/test_provider.py`).
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `uv run pytest` and confirm everything passes.**
- [ ] **Step 5: Commit** `feat: add chat providers for Ollama and Claude`.

---

### Task 5: Agent tools

**Files:**
- Create: `src/janett_ai/core/agent/__init__.py`, `src/janett_ai/core/agent/tools.py`
- Modify: `src/janett_ai/core/drafting.py` (rename `_finish` to the public
  `finalize_drafts`, with the same behavior and callers updated)
- Test: `tests/core/test_agent_tools.py`

**Interfaces:**
- Consumes: `Skill`, `AGENT_TOOLS` (Task 3); `ToolSpec` (Task 4); `Finding`
  (Task 1); `Store.add_rule`, `evaluate`, `spec.search`, `FIELDS`.
- Produces:
  - `@dataclass class AgentContext`, with fields `store: Store`,
    `capture_id: int`, `records: list[dict]`, `non_dis: int`,
    `requirement: Requirement`, `skill: Skill`,
    `proposed: dict[str, Rule]` (default empty), `trials: dict[tuple[str, int], Verdict]`
    (default empty), `findings: list[Finding] | None = None`
    (`None` until `finish`), and `summary: str = ""`.
  - `TOOL_SPECS: dict[str, ToolSpec]`, keyed by every name in
    `AGENT_TOOLS`. Each spec has a JSON Schema with `required` listed.
  - `tools_for(skill: Skill) -> list[ToolSpec]`.
  - `call_tool(ctx: AgentContext, name: str, arguments: dict) -> dict`. It
    never raises. A tool error returns `{"error": "<readable message>"}`. A
    tool not in `ctx.skill.tools` returns
    `{"error": "tool <name> isn't allowed by skill <skill>"}`.

Tool behavior:

| Tool | Arguments | Returns |
|---|---|---|
| `list_requirements` | none | `{"target": id, "requirements": [{id, title, text}]}` for `skill.covers` |
| `capture_summary` | none | `dis_packets`, `non_dis`, and `pdu_types` (counts by type); `senders` (top 20 `{src, packets}`); `exercise_ids` and `protocol_versions` (counts); `first_ts_ns`, `last_ts_ns` |
| `query_packets` | `where: [{field, op: eq\|ne\|lt\|gt\|in, value}]` (optional), `fields: [str]` (optional), `limit` (1–50, default 20) | `{"matched": n, "rows": [...]}`; rows always include `index`; an unknown field is an error |
| `search_spec` | `query: str` | `{"excerpts": [{page, text}]}`, or an empty list with `"note": "The DIS standard isn't mounted, so there's nothing to search."` |
| `propose_rule` | `rule`: a `RuleDraft` object | Validates it, applies `finalize_drafts([draft], ctx.requirement)`, and checks that `kind` is in `skill.rule_kinds`. Then `store.add_rule` as a draft, saved in `ctx.proposed`. Returns `{"rule_id", "version"}`, or the validation errors |
| `trial_run` | `rule_id: str` | Only for rules in `ctx.proposed`. Evaluates over `ctx.records`. Returns `{"provisional": true, outcome, checked, failed, packets (first 50), detail}` and records the verdict in `ctx.trials` |
| `finish` | `findings: [{rule_id, explanation}]`, `summary: str` | Each `rule_id` must have a failing trial. The finding's `packets` are that trial's packets, `requirement` is the target, and `note` is the explanation. Sets `ctx.findings` and `ctx.summary`; returns `{"accepted": n}`. An empty list is allowed |

- [ ] **Step 1: Write the failing tests.** Build the context from a
  generated capture (`generate(Scenario(faults=["bad_length"]))`) and a
  `tmp_path` store, with the requirement `UC1.4` and the built-in
  `header-identification` skill.
  - `test_capture_summary_counts`: `dis_packets == len(records)`.
  - `test_query_packets_filters_and_limits`: `where length ne
    datagram_length` isn't expressible, so instead filter `pdu_type eq 1`
    with `limit` 5. Expect 5 rows, each with `index`, and `matched` greater
    than or equal to 5.
  - `test_query_packets_unknown_field_is_error`.
  - `test_propose_rule_saves_draft`: the result has a `rule_id` starting
    with `AI-`, `store.rules("draft")` contains it, and `cites` is
    `["UC1.4"]`.
  - `test_propose_rule_wrong_kind_is_error`: a `uniqueness` rule is
    rejected under `header-identification`.
  - `test_trial_run_unknown_rule_is_error`: trial-running the seed rule ID
    returns an error.
  - `test_finish_takes_packets_from_trial`: propose a rule that copies
    the seed UC1.4 rule's `kind`, `applies_to`, and `params` under a new
    ID. Trial it, then `finish` with that `rule_id`.
    `ctx.findings[0].packets` equals the trial packets, which equal the
    planted packets.
  - `test_finish_rejects_untrialed_rule`.
  - `test_disallowed_tool_is_error`: a skill whose `tools` lacks
    `search_spec`.
  - `test_call_tool_never_raises`: `call_tool(ctx, "query_packets", {"limit": "x"})`
    returns `{"error": ...}`.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `uv run pytest` and confirm everything passes.**
- [ ] **Step 5: Commit** `feat: add agent tools over captures, rules, and the spec`.

---

### Task 6: Agent loop

**Files:**
- Create: `src/janett_ai/core/agent/loop.py`
- Test: `tests/core/test_agent_loop.py`

**Interfaces:**
- Consumes: `AgentContext`, `tools_for`, `call_tool` (Task 5);
  `ChatProvider`, `FakeChatProvider`, `ChatTurn`, `ToolCall` (Task 4).
- Produces:
  - `MAX_STEPS = 15`, `TIME_LIMIT_S = 300`.
  - `class AgentResult(BaseModel)`: `status: Literal["done", "failed", "stopped"]`,
    `findings: list[Finding]`, `summary: str`, `error: str | None`.
  - `system_prompt(ctx: AgentContext) -> str`: a fixed preamble, then
    `ctx.skill.body`, then the target requirement's ID, title, and text,
    then the record fields from `FIELDS` with their descriptions.
    The preamble states:
    - You are a DIS conformance analyst.
    - Work only on the target requirement.
    - Use tools and never guess packet numbers.
    - Every finding must name a rule you trial-ran that failed.
    - Call `finish` when you're done, even when you found nothing.
  - `run_agent(provider, ctx, record, stop_requested=lambda: False, max_steps=MAX_STEPS, time_limit_s=TIME_LIMIT_S, think=False, clock=time.monotonic) -> AgentResult`.
    `record(kind: str, content: dict) -> None` is called for every step.

The loop's algorithm:

```
messages = [{"role": "user", "content": "Start. Check the capture against the target requirement."}]
for step in range(max_steps):
    if stop_requested(): return stopped("stopped by the user")
    if clock() - start > time_limit_s: return stopped("time limit reached")
    try: turn = provider.chat(system, messages, tools_for(skill), think)
    except ProviderError as e: record("error", {"message": str(e)}); return failed(str(e))
    record("model", {"text", "thinking", "tool_calls": [{id, name, arguments}]})
    append the assistant message
    if not turn.tool_calls:
        append user "Call a tool, or call finish to end the run."; continue
    for call in turn.tool_calls:
        args = call.arguments, parsed with json.loads when it's a str;
               on failure or a non-dict, result = {"error": "arguments must be a JSON object"}
        otherwise, result = call_tool(ctx, call.name, args)
        record("tool", {"name", "arguments", "result"})
        append the tool message (content = json.dumps(result))
    if ctx.findings is not None: return done(ctx.findings, ctx.summary)
return stopped("step limit reached (15 steps)")
```

`stopped(...)` keeps any findings the agent produced (that is, empty ones),
and sets `error` to the reason.

- [ ] **Step 1: Write the failing tests** with `FakeChatProvider` and the
  Task 5 context fixture (copy it into the test module or make it a shared
  `conftest.py` fixture).
  - `test_happy_path`: the fake makes three turns:
    1. `propose_rule` with the seed UC1.4 rule's body under a new ID.
    2. `trial_run` on the returned ID. The fake must know the ID in
       advance: `finalize_drafts` makes `AI-<id>`.
    3. `finish`.

    Expect `status == "done"` and findings packets equal to the planted
    packets. The recorded kinds are `model, tool, model, tool, model, tool`.
  - `test_unknown_tool_goes_back_to_model`: the first turn calls
    `"rm_rf"`, and the second calls `finish` with `[]`. Expect status
    `done`, and the first tool result contains `"error"`.
  - `test_string_arguments_parsed`: arguments are `'{"limit": 3}'` for
    `query_packets`.
  - `test_bad_json_arguments_is_error_result`.
  - `test_text_only_turn_gets_nudged`: the fake's second call sees the
    nudge as the last user message.
  - `test_step_limit`: the fake always returns a `capture_summary` call,
    with `max_steps=3`. Expect `stopped` with an error that mentions the
    step limit, and exactly 3 provider calls.
  - `test_time_limit`: a fake clock that jumps 400 s after the first step.
  - `test_stop_requested`.
  - `test_provider_error_fails_run`: the fake raises
    `ProviderError(message="connection refused")`. Expect `failed`, and
    `error` contains "connection refused".
  - `test_system_prompt_contains_skill_and_requirement`.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `uv run pytest` and confirm everything passes.**
- [ ] **Step 5: Commit** `feat: add the agent loop with step and time limits`.

---

### Task 7: Agent runs in the store and API

**Files:**
- Modify: `src/janett_ai/core/store.py`, `src/janett_ai/api/app.py`,
  `src/janett_ai/api/main.py`
- Test: `tests/core/test_store.py`, `tests/api/test_app.py`

**Interfaces:**
- Consumes: `run_agent`, `AgentContext` (Tasks 5–6); `available_models`,
  `chat_provider` (Task 4); `approved_skill_for` (Task 3); `score_findings`
  (Task 1).
- Produces:
  - Table `agent_runs`: `id`, `capture_id`, `requirement_id`, `skill_name`,
    `skill_version`, `model`, `think`, `status`,
    `findings` (JSON, nullable), `summary`, `error`,
    `created DEFAULT CURRENT_TIMESTAMP`, `finished`, and `seconds`.
  - Table `agent_steps`: `(run_id, step, kind, content JSON)`, with primary
    key `(run_id, step)`.
  - `Store.add_agent_run(capture_id, requirement_id, skill_name, skill_version, model, think) -> int`
    (status `running`).
  - `Store.add_agent_step(run_id: int, kind: str, content: dict) -> int`.
    Returns the step number, starting at 1.
  - `Store.finish_agent_run(run_id, status, findings: list[Finding], summary: str, error: str | None, seconds: float) -> None`.
  - `Store.agent_run(run_id) -> dict`, with all columns plus `steps` (a
    list of `{step, kind, content}`) and `findings` as a list of `Finding`
    dicts. Raises `KeyError` when the run is missing.
  - `Store.agent_runs(capture_id: int | None = None) -> list[dict]`, newest
    first, without `steps`.
  - `Store.running_agent_run() -> int | None`.
  - `Store.fail_running_agent_runs(reason: str) -> int`, called once in
    `create_app` with `"interrupted by a restart"`.
  - `create_app(..., chat_provider: Callable[[str], ChatProvider] = llm.chat_provider, models: Callable[[], list[dict]] = llm.available_models)`.
    Import from `janett_ai.llm` inside `api/app.py`. That's allowed:
    `api` isn't `core`.
  - `GET /models` returns `models()`.
  - `POST /agent-runs` takes
    `{"capture_id", "requirement_id", "model", "think": false}`. Errors:
    - 404: unknown capture or requirement.
    - 422: no approved skill covers the requirement ("No approved skill
      covers UC2.3.").
    - 422: an unknown model.
    - 409: a run is already `running`.

    Otherwise, it builds the context (records through `records_of`), adds
    the run, starts a daemon thread named `agent-run-<id>`, and returns
    `{"id": run_id}` with status 202. The thread calls `run_agent` with
    `record=lambda kind, content: store.add_agent_step(run_id, kind, content)`
    and finishes the run in `finally`. An unexpected exception becomes
    `failed` with its message.
  - `GET /agent-runs/{id}` returns `Store.agent_run` plus `"score"`
    (`score_findings` over the findings, or `null` while running or with
    no ground truth), plus `"proposed"`: the rules whose IDs appear in that
    run's `propose_rule` tool steps, with their current status.
  - `GET /captures/{id}/agent-runs` returns `Store.agent_runs(id)`.
  - `POST /agent-runs/{id}/stop` sets the run's stop event and returns
    `{"stopping": true}`. It returns 409 when the run isn't running.

- [ ] **Step 1: Write the failing tests.** The `make` fixture passes
  `chat_provider=lambda _id: fake` and
  `models=lambda: [{"id": "fake:m", "label": "Fake", "default": True}]`.
  Wait for completion by polling `GET /agent-runs/{id}` until the status
  isn't `running`, for at most 5 s.
  - `test_agent_run_done_and_scored`: use the Task 6 happy-path turns.
    Expect status `done`, `score[0].recall == 1.0`, `steps` with 6 entries,
    and one `proposed` rule with status `draft`.
  - `test_agent_run_provider_failure`: expect status `failed`, with the
    error text present.
  - `test_agent_run_no_skill_is_422` for UC2.3.
  - `test_agent_run_unknown_model_is_422`.
  - `test_second_run_is_409`: a fake whose `chat` blocks on a
    `threading.Event` until the test releases it.
  - `test_stop_agent_run`: blocking fake; stop, release, then expect status
    `stopped`.
  - `test_restart_fails_running_runs` (store): add a running run, call
    `fail_running_agent_runs`, and expect `failed` with the reason.
  - `test_models_lists_choices`.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `uv run pytest` and confirm everything passes.**
- [ ] **Step 5: Commit** `feat: run the agent in the background and record its trace`.

---

### Task 8: UI split and the Manual review screen

**Files:**
- Create: `src/janett_ai/ui/common.py`, `src/janett_ai/ui/manual.py`
- Modify: `src/janett_ai/ui/app.py`, `src/janett_ai/ui/client.py`
- Test: `tests/ui/test_manual.py`, `tests/ui/test_client.py`,
  `tests/ui/test_callbacks.py`

**Interfaces:**
- Consumes: the Task 2 routes.
- Produces:
  - `ui/common.py` holds the styles, `error_alert`, `_guarded`, `_render`,
    `_field`, and `_clicked`, moved from `app.py` without behavior change.
    `app.py` imports them, and existing tests keep passing. Update imports
    in tests if needed.
  - `ApiClient` methods:
    - `packets(capture_id) -> dict`
    - `submit_review(capture_id, seconds: int, flags: list[dict]) -> dict`
    - `manual_review(review_id) -> dict`
    - `manual_reviews(capture_id) -> list[dict]`
  - `manual.layout() -> html.Div` and `manual.register(app, client) -> None`.
    Every screen module follows this pattern.
  - Tabs, in order: `captures`, `manual`, `ai`, `compare`, `skills`, and
    `rules`. Labels: "Captures", "Manual review", "AI analysis", "Compare",
    "Skills", and "Rules". The `ai`, `compare`, and `skills` panels are
    empty placeholders until Tasks 9–11. The **Results** panel stays until
    Task 11 moves it.

The screen, top to bottom:
1. A capture dropdown, then **Start review**, which stores the start time in
   a `dcc.Store` and loads the packets.
2. A `dash_table.DataTable` of the rows, with `filter_action="native"`,
   `sort_action="native"`, `row_selectable="multi"`, `page_size=25`, and
   row `id` set to `index`. The columns are `index`, `src`, `pdu_type`,
   `protocol_version`, `exercise_id`, `protocol_family`,
   `expected_family`, `length`, `datagram_length`, `status_tei`,
   `status_lvc`, `status_cei`, `entity_site`, `entity_app`, and
   `entity_number`. Show "Showing the first 5000 packets" when `truncated`
   is true.
3. A requirement dropdown (`drafting == "now"` only), a note input, and
   **Flag selected**. It appends `{requirement, packets: selected_row_ids, note}`
   to a flags `dcc.Store`. With no rows selected, it shows "Select one or
   more packets first."
4. A flags list with a **Remove** button on each flag.
5. **Submit review**, which posts with
   `seconds = round(time.time() - start)` and shows the score table: each
   requirement's planted, detected, false alarms, precision, and recall as
   percentages. With no ground truth, it shows "This capture has no planted
   faults, so there's nothing to score against."

- [ ] **Step 1: Write the failing tests** for the pure helpers in
  `manual.py`, using the existing `FakeClient` pattern:
  - `add_flag(flags: list[dict], requirement: str | None, selected: list[int] | None, note: str) -> tuple[list[dict], str | None]`
    returns the new flags and a message. Test the no-selection and
    no-requirement messages, and the happy path.
  - `score_table(score: list[dict] | None) -> html.Div`: the text contains
    "50 %" for precision 0.5 and the no-ground-truth sentence for `None`.
  - `submit(client, capture_id, start: float, flags, now: float) -> tuple[html.Div, html.Div | None]`:
    test that `client.submit_review` gets `seconds == 42` for
    `now - start == 42.2`, and that an `ApiError` becomes an alert.
  - Client tests for the four methods' paths, using the existing
    `MockTransport` style in `test_client.py`.
  - `test_layout_has_six_tabs` in `test_callbacks.py`.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `uv run pytest` and `uv run ruff check` and confirm
  both pass.**
- [ ] **Step 5: Commit** `feat: add the manual review screen`.

---

### Task 9: AI analysis screen

**Files:**
- Create: `src/janett_ai/ui/agent.py`
- Modify: `src/janett_ai/ui/app.py`, `src/janett_ai/ui/client.py`
- Test: `tests/ui/test_agent.py`, `tests/ui/test_client.py`

**Interfaces:**
- Consumes: the Task 7 routes; the existing `client.review` and
  `client.approve`.
- Produces:
  - `ApiClient` methods:
    - `models() -> list[dict]`
    - `start_agent(capture_id, requirement_id, model, think) -> dict`
    - `agent_run(run_id) -> dict`
    - `agent_runs(capture_id) -> list[dict]`
    - `stop_agent(run_id) -> dict`
  - Helpers in `agent.py`:
    - `trace_view(steps: list[dict]) -> html.Div`
    - `findings_view(run: dict) -> html.Div`
    - `proposed_view(run: dict) -> html.Div`
    - `status_line(run: dict) -> str`

The screen, top to bottom:
1. The controls:
   - Dropdowns for the capture, the requirement (`drafting == "now"`), and
     the model (from `client.models()`, with the default preselected).
   - A **Show thinking** checklist (off by default).
   - **Run agent** and **Stop** buttons.
   - A dropdown of earlier runs for the capture, which replays a stored
     run.
2. The status line. For a running run: "Running: step 4 of 15 · 37 s".
   For a finished run: "Done in 82 s · 2 findings", "Failed: <error>", or
   "Stopped: <error>".
3. The trace. Each step is a card. A model step shows the model's text and
   a list of the tools it called. A tool step shows the tool name,
   arguments as JSON, and the result as JSON truncated to 2000 characters.
   Thinking appears in an `html.Details` labeled "Thinking". An error step
   is red.
4. The proposed rules. Each shows its ID, kind, and status, with
   **Review** and **Approve** buttons that call the existing client
   methods.
5. The findings: a table of requirement, rule, packets, and explanation,
   then the summary, then the score table, using the `manual.score_table`
   helper.

A `dcc.Interval(id="agent-poll", interval=1000)` is enabled only while the
shown run's status is `running`.

- [ ] **Step 1: Write the failing tests.**
  - `trace_view` with one step of each kind: the text contains the tool
    name, a 3000-character result is cut to 2000 characters plus "…",
    and thinking appears only when present.
  - `status_line` for running, done, failed, and stopped.
  - `findings_view` with no findings says "The agent reported no findings."
  - `proposed_view` lists the rule IDs with the buttons' pattern-matching
    IDs, `{"type": "agent-rule-action", ...}`.
  - A start-run helper `start(client, capture_id, requirement_id, model, think) -> tuple[int | None, html.Div | None]`:
    a 409 `ApiError` becomes an alert that shows the API's message.
  - Client path tests.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `uv run pytest` and `uv run ruff check` and confirm
  both pass.**
- [ ] **Step 5: Commit** `feat: add the AI analysis screen with a live trace`.

---

### Task 10: Skills screen

**Files:**
- Create: `src/janett_ai/ui/skills.py`
- Modify: `src/janett_ai/ui/app.py`, `src/janett_ai/ui/client.py`
- Test: `tests/ui/test_skills.py`, `tests/ui/test_client.py`

**Interfaces:**
- Consumes: the Task 3 routes.
- Produces:
  - `ApiClient` methods:
    - `skills() -> list[dict]`
    - `skill(name, version) -> dict`
    - `save_skill(name, text) -> dict`
    - `skill_action(action: str, name: str, version: int) -> dict`
  - The screen:
    1. A table of skill versions: name, version, status, and covers.
       Selecting a row loads its text into a `dcc.Textarea`, about 30 rows,
       in a monospace font.
    2. **Save as new version**, which posts the text and reselects the new
       draft.
    3. **Review**, **Approve**, and **Retire** for the selected version.
    4. A note under the table: "The agent uses the newest approved version
       of the skill that covers the chosen requirement."

- [ ] **Step 1: Write the failing tests.**
  - `skills_table(rows) -> dash_table.DataTable` has the four columns.
  - `save(client, name, text) -> tuple[dict | None, html.Div | None]`:
    a 422 `ApiError` becomes an alert with the parse message.
  - `action_buttons_disabled(status: str) -> dict[str, bool]`:
    - `draft`: only **Review** is enabled.
    - `reviewed`: only **Approve**.
    - `approved`: only **Retire**.
    - `retired`: none.
  - Client path tests.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `uv run pytest` and `uv run ruff check` and confirm
  both pass.**
- [ ] **Step 5: Commit** `feat: add the skills screen`.

---

### Task 11: Compare screen

**Files:**
- Create: `src/janett_ai/ui/compare.py`
- Modify: `src/janett_ai/api/app.py`, `src/janett_ai/ui/app.py`,
  `src/janett_ai/ui/client.py`
- Test: `tests/api/test_app.py`, `tests/ui/test_compare.py`,
  `tests/ui/test_callbacks.py`

**Interfaces:**
- Consumes: Tasks 2 and 7, and the existing runs, results, explain, and
  export code.
- Produces:
  - `GET /captures/{id}/compare` returns:

    ```json
    {"capture_id": 1, "has_ground_truth": true,
     "rows": [{"requirement": "UC1.4", "title": "...",
               "manual": {"planted": 2, "detected": 2, "false_alarms": 0,
                          "precision": 1.0, "recall": 1.0, "seconds": 140,
                          "review_id": 3} | null,
               "ai": {"planted": 2, "detected": 2, "false_alarms": 0,
                      "precision": 1.0, "recall": 1.0, "seconds": 61,
                      "run_id": 7, "model": "ollama:ornith-1.5:35b"} | null,
               "rules": {"planted": 2, "detected": 2, "false_alarms": 0,
                         "precision": 1.0, "recall": 1.0, "run_id": 4} | null}]}
    ```

    - It has one row for each `drafting == "now"` requirement.
    - `manual` comes from the newest manual review of the capture.
      `seconds` is the review's total time.
    - `ai` comes from the newest `done` agent run for that requirement.
    - `rules` comes from the newest rule run of the capture, using the
      existing `score`.
    - Without ground truth, the score fields are `null`, but `seconds`,
      `review_id`, and `run_id` stay.
  - `ApiClient.compare(capture_id) -> dict`.
  - `compare.comparison_table(data: dict) -> html.Div`. It has one row for
    each requirement, with column groups **Manual**, **AI agent**, and
    **Approved rules**, each showing recall, precision, and time. A missing
    side shows "Not run". Without ground truth, it shows the
    no-ground-truth sentence once, above the table.
  - The **Results** tab goes away. Its controls move to the bottom of
    **Compare** under the heading "Approved rules run", unchanged in
    behavior:
    - the **Run approved rules** button (moved from **Captures**)
    - the run dropdown
    - the results table and explanation panel
    - **Export JSON** and **Export CSV**

    The tabs become exactly the six from Task 8.

- [ ] **Step 1: Write the failing tests.**
  - API `test_compare_three_sides`, on a `bad_length` capture:
    1. Post a manual review that flags the planted packets.
    2. Finish a fake agent run (Task 7 fixture).
    3. Make a rule run.

    Expect `UC1.4` to have all three sides with recall 1.0.
  - API `test_compare_no_ground_truth`: upload a capture, then expect
    `has_ground_truth` false and `null` scores.
  - API `test_compare_missing_capture_is_404`.
  - UI `comparison_table` shows "Not run" for a missing side, and the time
    is formatted as "2 min 20 s" for 140 s.
  - UI `test_layout_tabs_exact`: the tab values are
    `["captures", "manual", "ai", "compare", "skills", "rules"]`, and no
    `panel-results` exists.
  - Existing results, explain, and export callback tests pass against
    their new location.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `uv run pytest` and `uv run ruff check` and confirm
  both pass.**
- [ ] **Step 5: Commit** `feat: add the compare screen and fold results into it`.

---

### Task 12: Deployment, docs, and a live Ornith check

**Files:**
- Modify: `compose.yaml`, `.env.example`, `README.md`, `CLAUDE.md`,
  `docs/architecture/data-model.md` (add the missing columns
  `requirement_id` and `seconds` to `agent_runs`, then render)
- Create: `tests/live/test_ornith.py`
- Modify: `pyproject.toml` (register a `live` pytest marker; the default
  run excludes it with `addopts = "-m 'not live'"`)

**Interfaces:**
- Consumes: everything above.

- [ ] **Step 1: Compose and env.**
  - In the API service, `JANETT_LLM` defaults to `ollama` and
    `JANETT_LLM_MODEL` defaults to `ornith-1.5:35b`.
  - Add `JANETT_OLLAMA_HOST: ${JANETT_OLLAMA_HOST:-http://host.docker.internal:11434}`.
  - Mirror these in `.env.example` with one comment line each.
  - `ANTHROPIC_API_KEY` stays, documented as optional and as the switch
    that shows Claude in the model list.
- [ ] **Step 2: Write the live test** `test_agent_finishes_on_ornith_9b`. It
  is marked `live` and skipped unless Ollama answers at
  `JANETT_OLLAMA_HOST` (default `http://localhost:11434`) and lists
  `ornith-1.5:9b`.
  1. Generate a capture with `["bad_length"]`.
  2. Build the context for UC1.4 with the built-in skill.
  3. Call `run_agent(OllamaChat("ornith-1.5:9b", host), ...)`.
  4. Assert that `status in ("done", "stopped")`, that `error` doesn't say
     "failed", and that at least one `tool` step was recorded.

  This proves the wiring works, not that the findings are right. Print the
  findings and the score so a person can read them.
- [ ] **Step 3: Run** `uv run pytest -m live -s` on the DGX. Expected: PASS.
  Record the printed findings and score in the task report.
- [ ] **Step 4: Docs.**
  - README: replace the Demo section with a "Two modes" walkthrough:
    1. Generate a capture with faults.
    2. **Manual review**: flag what you find, then submit.
    3. **AI analysis**: pick a requirement and Ornith, then run.
    4. Approve the agent's rules.
    5. **Compare**.

    Add a "Models" section covering the Ornith default, the
    `ollama pull ornith-1.5:35b` step, and Claude as optional.
  - CLAUDE.md: add `uv run pytest -m live` under Commands, and a note that
    skills live in `src/janett_ai/skills/`.
- [ ] **Step 5: Docker check.** Run `docker compose up -d --build --wait`.
  Then, from the `api` container, call `GET /models` and `GET /skills` and
  confirm both return 200 with the expected entries.
- [ ] **Step 6: Commit** `chore: default to local Ornith and document the two modes`.
