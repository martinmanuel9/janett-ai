# Observer, controller, and citations implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Split each agent run into a controller, an observer, and a critic. Back every rule and finding with an exact, code-checked quote from the spec. Find those quotes with local hybrid search: SQLite FTS5 plus `sqlite-vec`, with Ollama `bge-m3` embeddings.

**Architecture:**
- The specs are split into passages (chunks) stored in the existing SQLite file, with an FTS5 index and a `vec0` index over the same rows.
- `core/citations.py` checks quotes.
- `core/agent/roles.py` wraps the existing agent loop, the controller, in rounds. The observer and critic run after each round, then the controller makes a decision.
- The API returns observations, decisions, and resolved citations.
- The Dash UI shows two lanes and a citation side panel.

**Tech stack:**
- Python 3.12, FastAPI, Dash 4.5 with `janett_ui`, SQLite with FTS5.
- New dependency: `sqlite-vec` (0.1.9 verified on this aarch64 host).
- Ollama `/api/embed` with `bge-m3` (1,024 dimensions, verified locally).
- pytest, ruff, and Playwright for e2e.

**Spec:** `docs/design.md`, decisions D47–D57 (slice 5). Earlier decisions still bind, especially D1 (deterministic code produces every verdict), D41 (not evaluated), and D46 (inspector).

## Global constraints

- Deterministic code produces every verdict. The observer never changes a verdict, a finding, or a score (D48).
- Licensed DIS standard text never enters git or the Docker image. DIS seed rules store only a location `{page, passage}` (D53). Test fixtures use invented text.
- Everything runs locally: Ollama at `JANETT_OLLAMA_HOST`, with no Supabase, Vercel, Linear, or cloud vector store. Claude appears only when `ANTHROPIC_API_KEY` is set.
- UIs bind to 100.121.141.87 in compose, never 0.0.0.0 on the host.
- Exact values:
  - Observer budget: default 20, range 0–50.
  - Controller rounds: default 1, range 1–3.
  - Run time limit: 900 s.
  - Controller steps per round: 15 (`MAX_STEPS`).
  - Passage size: at most 800 characters. A block under 80 characters merges into the next one.
  - Reciprocal rank fusion: k = 60, with 20 candidates from each index.
  - Search results: 5 by default.
  - Embedding batch: 32.
  - Default embedding model: `bge-m3`. Setting: `JANETT_EMBED_MODEL`. The value `hash` selects the offline test embedder.
- Default critic: `ollama:qwen3.6:latest` when the run's model is an Ornith model, `ollama:ornith-1.5:35b` for any other model, and `scripted:demo` when the run's model is `scripted:demo`.
- Status strings:
  - Citation: `verified`, `unverified`, `invalid`.
  - Finding: `confirmed`, `inconclusive`.
  - Observation assessment: `agree`, `dispute`, `unsupported`, `error`.
  - Critique stance: `uphold`, `challenge`.
  - Decision action: `accept`, `revise_rule`, `rerun_observer`, `stop`.
- UI copy follows the Google developer documentation style: sentence case, no "simply" or "just", and bold for UI element names in docs.
  - Unverified DIS chip: "Quote needs the DIS spec".
  - Inconclusive reason format: "Quote not found in RFC 8200 §3".
- Dash callback rules from slice 3 still hold. `tests/ui/test_callbacks.py` enforces them.
- Commits end with:

  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  Claude-Session: https://claude.ai/code/session_01WQ3CuGkoCShHztoNzDKyeS
  ```

## Review focus

1. **A PDF whose text has no blank lines.** pypdf usually returns single newlines. Chunking must still produce passages of 800 characters or less, split at sentence ends, never one giant chunk. The test is in Task 1.
2. **Quotes that differ only in whitespace or line breaks.** PDF and RFC text wraps lines, so a model's quote without the line breaks must verify, and the highlight offsets must still land on the original text. The test is in Task 1.
3. **Ollama down or the embedding model missing at startup.** The app must start, keyword search must still work, and the vector index stays empty, with a logged warning and no crash. The test is in Task 2.
4. **An agent run on DIS with no PDF mounted.** `propose_rule` must still accept uncited rules, and the findings must come back inconclusive with "Quote needs the DIS spec". They must not raise, and they must not be silently confirmed. The test is in Task 3.
5. **A model that never calls the observer, critic, or decision tool, or calls it with junk.** It gets one nudge. After that, the observation becomes `error`, a missing critique is skipped, or the decision becomes `stop` with the reason "The controller gave no valid decision." The run still finishes `done`. The test is in Task 4.

---

### Task 1: Passages, keyword passage search, and citation checks

**Files:**
- Create: `src/janett_ai/core/chunks.py`
- Create: `src/janett_ai/core/citations.py`
- Modify: `src/janett_ai/core/store.py` (the new tables `spec_chunks` and `chunk_fts`, and the methods below)
- Modify: `src/janett_ai/core/spec.py` (after `index_pdf` and `index_rfcs` write pages, they call `index_chunks`)
- Test: `tests/core/test_chunks.py`, `tests/core/test_citations.py`

**Interfaces:**
- Produces:
  - `chunk_spans(text: str, max_chars: int = 800, min_chars: int = 80) -> list[tuple[int, int]]` returns offsets into `text`.
  - `@dataclass(frozen=True) class Chunk: corpus: str; chunk_id: str; page: int | str; passage: int; start: int; end: int; text: str`.
  - `chunk_id_for(page: int | str, passage: int) -> str`. The format is `"8200 §3#2"` for an RFC and `"p42#3"` for a DIS page. Passages are numbered from 1.
  - `index_chunks(store: Store, corpus: str) -> int` chunks every page of the corpus, replaces its chunks, and returns the count.
  - `keyword_chunks(store: Store, query: str, corpus: str, k: int) -> list[Chunk]`.
  - Store methods:
    - `replace_chunks(corpus: str, chunks: list[Chunk]) -> None`
    - `chunk(corpus: str, chunk_id: str) -> Chunk | None`
    - `chunks_on_page(corpus: str, page: int | str) -> list[Chunk]`
    - `spec_page(corpus: str, page: int | str) -> str | None`, the full page or section text
    - `search_chunks_fts(match: str, k: int, corpus: str) -> list[Chunk]`
    - `chunk_count(corpus: str) -> int`
  - Citation types in `core/citations.py`:
    - `Citation(BaseModel)`, with `corpus: Literal["dis","ipv6"]`, `page: int | str`, `quote: str | None = None`, and `passage: int | None = None`. It needs a quote or a passage.
    - `ResolvedCitation(BaseModel)`, with `corpus`, `page`, `chunk_id: str | None`, `quote: str | None`, `start: int | None`, `end: int | None`, `status: Literal["verified","unverified","invalid"]`, `reason: str`, and `label: str` (`"RFC 8200 §3"` or `"DIS p. 42"`).
  - Citation functions:
    - `resolve(store: Store, citation: Citation) -> ResolvedCitation`. The `start` and `end` offsets point into the page text.
    - `cite_chunk(store: Store, corpus: str, chunk_id: str, quote: str) -> ResolvedCitation`. The quote must appear inside that chunk.
    - `normalize(text: str) -> str` collapses whitespace runs to one space and strips the ends.

- [ ] **Step 1: Write failing tests.**
  - `test_chunk_spans_split_blank_lines_and_merge_short_blocks`: a heading of under 80 characters followed by a paragraph gives one span. Two paragraphs give two spans.
  - `test_chunk_spans_split_long_text_without_blank_lines_at_sentence_ends`: 3,000 characters of sentences joined by single newlines. Every span is at most 800 characters and ends right after `.`. The spans cover the text in order, with no overlap.
  - `test_chunk_ids`: `chunk_id_for("8200 §3", 2) == "8200 §3#2"` and `chunk_id_for(42, 3) == "p42#3"`.
  - `test_index_rfcs_creates_chunks`: after `index_rfcs(store)`, `store.chunk_count("ipv6") > 100`, and every chunk's text equals `spec_page(...)[start:end]`.
  - `test_resolve_quote_ignoring_whitespace`:
    - Take an RFC 8200 §3 sentence that wraps across a line, and quote it on one line. It returns `verified`, and `normalize(page_text[start:end]) == normalize(quote)`.
    - A quote that isn't in the section returns `invalid` with the reason `"Quote not found in RFC 8200 §3"`.
  - `test_resolve_location_reads_passage_text`: `Citation(corpus="dis", page=1, passage=1)` against a store seeded with an invented DIS page returns `verified`, with `quote ==` that chunk's text.
  - `test_resolve_unindexed_dis_is_unverified`: an empty DIS corpus returns `unverified` with the reason `"Quote needs the DIS spec"`.
  - `test_cite_chunk_rejects_quote_from_another_chunk`: returns `invalid`.
- [ ] **Step 2: Run the tests and confirm they fail.** Run `uv run pytest tests/core/test_chunks.py tests/core/test_citations.py -q`. Expected: import errors.
- [ ] **Step 3: Implement the code.**
  - Algorithm for `chunk_spans`:
    1. Split on blank lines into blocks.
    2. Split any block over `max_chars` greedily at sentence ends: the regex `(?<=[.;:])\s+`. A sentence that is still too long is hard-split at `max_chars`.
    3. Merge any block under `min_chars` into the following block, unless the merge would exceed `max_chars`.
    4. Trim the whitespace at the edges of each span.
  - Map quotes to original offsets with a normalized-index map from normalized text to original positions.
  - Store tables:
    - `spec_chunks(corpus, chunk_id, page, passage, start, end_, text, PRIMARY KEY (corpus, chunk_id))`
    - `chunk_fts USING fts5(corpus UNINDEXED, chunk_id UNINDEXED, text)`
  - Keep `spec_pages` and the existing `search()` working, because drafting uses them.
  - Keyword match uses the same `" OR "` word quoting as `spec.search`.
- [ ] **Step 4: Run the tests and confirm they pass.** Run `uv run pytest -q` and `uv run ruff check . && uv run ruff format --check src tests`. Expected: all pass.
- [ ] **Step 5: Commit.** Message: `feat: split specs into passages and check citation quotes`.

### Task 2: Local embeddings and hybrid search

**Files:**
- Create: `src/janett_ai/core/embeddings.py`
- Create: `src/janett_ai/core/search.py`
- Modify: `pyproject.toml` (add `sqlite-vec`) and `uv.lock`
- Modify: `src/janett_ai/core/store.py`. Load `sqlite_vec` on the connection. If loading fails, set `self.vectors_available = False` and log a warning. Add the `chunk_vec` table, created per corpus with the needed dimension.
- Modify: `src/janett_ai/api/app.py`. `create_app(..., embedder: Embedder | None = None)` runs a background thread that calls `embed_corpus` for `ipv6` at startup and for `dis` after the PDF is indexed.
- Modify: `src/janett_ai/api/main.py`. Build the embedder with `embedder_from_env()`.
- Modify: `Dockerfile` only if the `sqlite-vec` wheel needs it. The verified `python:3.12-slim` image allows `enable_load_extension`.
- Modify: `compose.yaml` and `.env.example`. Add `JANETT_EMBED_MODEL` with the default `bge-m3`.
- Test: `tests/core/test_search.py`, `tests/core/test_embeddings.py`

**Interfaces:**
- Consumes: `Chunk`, `keyword_chunks`, and the store chunk methods from Task 1.
- Produces:
  - `class Embedder(Protocol): name: str; dimension: int | None; def embed(self, texts: list[str]) -> list[list[float]]`. It raises `EmbeddingError`.
  - `HashEmbedder(dimension: int = 256)` is a deterministic SHA-256 hashing of lowercase word tokens, L2-normalized, with name `"hash"`.
  - `OllamaEmbedder(model: str, host: str)` POSTs `{host}/api/embed` with `{"model", "input"}` and the `Content-Type: application/json` header.
  - `embedder_from_env(env=os.environ) -> Embedder` reads `JANETT_EMBED_MODEL` (default `"bge-m3"`, `"hash"` selects `HashEmbedder`) and `JANETT_OLLAMA_HOST`.
  - `embed_corpus(store: Store, embedder: Embedder, corpus: str) -> int` embeds in batches of 32. It skips the work when the meta key `f"vec:{corpus}"` equals `f"{embedder.name}:{dim}:{chunks_digest}"`.
  - Store methods:
    - `replace_vectors(corpus, dim, rows: list[tuple[str, list[float]]])`
    - `nearest_chunks(corpus, vector, k) -> list[Chunk]`
    - `vector_count(corpus) -> int`
  - `search_passages(store: Store, embedder: Embedder | None, query: str, corpus: str, k: int = 5) -> list[Chunk]` is hybrid with reciprocal rank fusion (k=60, 20 candidates per side). It falls back to keyword results only when the embedder is None, vectors are unavailable, the corpus has no vectors, or embedding the query raises.

- [ ] **Step 1: Write failing tests.**
  - `test_hash_embedder_is_deterministic_and_normalized`
  - `test_embed_corpus_skips_when_unchanged_and_rebuilds_on_model_change`: a counting fake embedder. The second call embeds 0 texts. A new embedder name embeds every chunk again, and `vector_count` stays equal to `chunk_count`.
  - `test_hybrid_finds_a_paraphrase_that_keyword_search_misses`: use a fake embedder that maps a chosen paraphrase and its target chunk to the same vector. The target is in `search_passages` results but not in `keyword_chunks`.
  - `test_search_falls_back_to_keywords_when_embedding_fails`: an embedder whose `embed` raises `EmbeddingError` gives the keyword results, with no exception.
  - `test_ollama_embedder_posts_json`: an `httpx.MockTransport` checks the path, the JSON body, and the header.
  - `test_app_starts_when_ollama_is_down` (Review focus 3): `create_app` with an `OllamaEmbedder` pointed at a closed port. `/health` returns 200, and an RFC keyword search through `search_passages` returns results.
- [ ] **Step 2: Run the tests and confirm they fail.**
- [ ] **Step 3: Implement the code.** Use `vec0` with `embedding float[{dim}]` and the chunk rowid as its rowid. Query with `WHERE embedding MATCH ? AND k = ?`.
- [ ] **Step 4: Run the full suite and lint, and confirm they pass.** Also run `docker compose -p janett-ai-s5 build api` from the worktree to confirm that the image installs `sqlite-vec`.
- [ ] **Step 5: Commit.** Message: `feat: add local vector search with sqlite-vec and Ollama embeddings`.

### Task 3: Cited rules, inconclusive findings, and scores

**Files:**
- Modify:
  - `src/janett_ai/core/rules/model.py`: `RuleDraft.citations: list[Citation] = []`, excluded from `rule_json_schema()`.
  - `src/janett_ai/core/rules/seed_rules.json` and `src/janett_ai/core/ipv6/seed_rules.json`: a `citations` entry on every seed rule.
  - `src/janett_ai/core/agent/tools.py`:
    - `search_spec` uses `search_passages` and returns `chunk_id`.
    - `propose_rule` takes `citations`.
    - `finish` sets each finding's status.
    - `AgentContext` gets `embedder: Embedder | None = None`.
  - `src/janett_ai/core/score.py`: `Finding.status` and `Finding.reason`, `RequirementScore.inconclusive: int = 0`, and inconclusive packets excluded from scoring.
  - `src/janett_ai/api/app.py`:
    - `GET /rules` and the run's `proposed` list add `resolved_citations`.
    - New `GET /spec/{corpus}/pages/{page}`.
    - `PUT /rules` keeps the current citations unless the body sends some, and returns 422 on an invalid citation.
    - `SCORE_FIELDS` adds `inconclusive`.
  - `src/janett_ai/testing.py`: `ScriptedChat` searches, then proposes with a citation.
  - `src/janett_ai/skills/*/SKILL.md`: one paragraph telling the agent to cite `chunk_id` and an exact quote.
- Test: `tests/core/test_cited_rules.py`, plus updates to `tests/core/agent/*`, `tests/core/test_score.py`, and `tests/api/test_contract.py`

**Interfaces:**
- Consumes: `Citation`, `ResolvedCitation`, `resolve`, and `cite_chunk` (Task 1), and `search_passages` (Task 2).
- Produces:
  - The `propose_rule` tool arguments are `{"rule": {...}, "citations": [{"chunk_id": str, "quote": str}]}`.
    - While `store.chunk_count(corpus) > 0`, at least one citation must resolve to `verified`, or the call returns a `ToolError` that names each failure, such as `"8200 §3#2: Quote not found in RFC 8200 §3"`.
    - When the corpus has no chunks, rules without citations are accepted.
    - Verified citations are stored as `Citation(corpus, page, quote)`.
  - `search_spec` returns `{"passages": [{"chunk_id", "source", "text"}]}`, where `source` is the citation label.
  - `Finding.status: Literal["confirmed","inconclusive"] = "confirmed"` and `Finding.reason: str = ""`. In `finish`, a finding is confirmed when any of its rule's citations resolves to `verified`. Otherwise it's inconclusive, with the reason of the first unresolved citation, or `"The rule cites no source."`.
  - `score_findings` and `score_labels` take inconclusive findings into account: packets flagged only by inconclusive findings are dropped from planted, detected, and false alarms, and counted in `inconclusive`.
  - `rule_citations(store: Store, rule: Rule) -> list[ResolvedCitation]` lives in `core/citations.py`.
  - `GET /spec/{corpus}/pages/{page}` returns `{"corpus", "page", "label", "text"}`, or 404. An RFC `page` arrives URL-encoded, such as `8200%20%C2%A73`. A DIS page is an integer string.

- [ ] **Step 1: Write failing tests.**
  - `test_every_seed_rule_has_a_citation`.
  - `test_ipv6_seed_citations_verify`: after `index_rfcs`, every IPv6 seed rule's citations resolve to `verified`.
  - `test_dis_seed_citations_verify_with_the_pdf`: skip unless the PDF at `JANETT_TEST_SPEC_PDF` (default `~/repos/janett-ai/standards/12781_2012.pdf`) exists. Index it, then every DIS seed citation resolves to `verified`.
  - `test_dis_seed_citations_carry_no_text`: no DIS seed citation has a `quote`.
  - `test_propose_rule_rejects_an_invalid_quote_when_the_rfcs_are_indexed`
  - `test_propose_rule_accepts_uncited_dis_rule_without_pdf_and_finding_is_inconclusive` (Review focus 4): a DIS context with an empty corpus. The finding has status `inconclusive` and the reason `"Quote needs the DIS spec"`, or `"The rule cites no source."` when uncited.
  - `test_inconclusive_packets_are_neither_found_nor_missed`: planted packets {1, 2}, a confirmed finding on {1}, and an inconclusive finding on {2}. The score has planted 1, detected 1, recall 1.0, and inconclusive 1.
  - `test_spec_page_endpoint` for the RFC label and for 404.
  - `test_put_rule_keeps_citations`.
  - The contract test adds `inconclusive` to the compare row keys.
- [ ] **Step 2: Run the tests and confirm they fail.**
- [ ] **Step 3: Implement the code.**
  - The IPv6 seed quotes are exact sentences copied from `core/data/rfc/rfc8200.txt` and `rfc4291.txt`.
  - The DIS seed locations come from reading the local PDF with `index_pdf` into a scratch store. Pick the passage that states each rule's requirement, and record only `{"corpus":"dis","page":N,"passage":M}`. Never commit PDF text, and don't paste it into the commit message or the report.
  - Drafted rules from `POST /requirements/{id}/draft` still have no citations. That path is unchanged in this slice.
- [ ] **Step 4: Run the full suite and lint, and confirm they pass.**
- [ ] **Step 5: Commit.** Message: `feat: cite rules with checked quotes and score inconclusive findings`.

### Task 4: Observer, critic, and controller rounds

**Files:**
- Create: `src/janett_ai/core/agent/roles.py`
- Modify:
  - `src/janett_ai/core/agent/loop.py`: `run_agent` takes `start_message: str = START_MESSAGE`. `TIME_LIMIT_S` stays the per-round controller limit.
  - `src/janett_ai/core/store.py`:
    - `agent_steps` adds `role TEXT NOT NULL DEFAULT 'controller'` and `round INTEGER NOT NULL DEFAULT 1`, through `_ADDED_COLUMNS`.
    - `agent_runs` adds `observer_budget INTEGER NOT NULL DEFAULT 20`, `rounds INTEGER NOT NULL DEFAULT 1`, and `critic_model TEXT`.
    - `add_agent_step(run_id, kind, content, role="controller", round=1)`.
  - `src/janett_ai/llm.py`:
    - `_OLLAMA_MODELS` adds `("qwen3.6:latest", "Qwen 3.6 36B (local)")`.
    - New `default_critic(model_id: str, env=os.environ) -> str | None` returns None when the default isn't available.
  - `src/janett_ai/api/app.py`:
    - `AgentRunRequest` adds `observer_budget: int = Field(20, ge=0, le=50)`, `rounds: int = Field(1, ge=1, le=3)`, and `critic: str = "auto"`, where `"auto"` uses `default_critic`, `"none"` turns the critic off, and anything else is a model ID validated like `model`.
    - `finish_agent` calls `run_roles`.
    - `GET /agent-runs/{id}` adds `observations` and `decisions`, rebuilt from the steps, and the settings.
  - `src/janett_ai/testing.py`: `ScriptedChat` answers the observe, critique, and decide tools.
- Test: `tests/core/agent/test_roles.py` and `tests/api/test_agent_runs.py`

**Interfaces:**
- Consumes: `run_agent`, `AgentContext`, `search_passages`, `cite_chunk`, and `Finding.status`.
- Produces, all in `core/agent/roles.py`:
  - `RunSettings(BaseModel)`, with `observer_budget: int = 20`, `rounds: int = 1`, and `time_limit_s: float = 900`.
  - `Critique(BaseModel)`, with `stance: Literal["uphold","challenge"]`, `reason: str`, and `citations: list[ResolvedCitation]`.
  - `Observation(BaseModel)`, with:
    - `round: int`, `packet: int`, `rule_id: str`, `rule_version: int`
    - `outcome: Literal["fail","pass","not_evaluated"]`, the rule's verdict on this packet
    - `assessment: Literal["agree","dispute","unsupported","error"]`
    - `explanation: str`, `citations: list[ResolvedCitation]`, `fields: list[str]`
    - `initial: dict | None`, the first answer when it was revised
    - `critique: Critique | None`
  - `Decision(BaseModel)`, with `round: int`, `action: Literal["accept","revise_rule","rerun_observer","stop"]`, `reason: str`, and `final: bool`, which is true when the run ends here.
  - `pick_packets(records, flagged: list[int], budget: int) -> list[int]` takes the flagged packets first, in index order. It fills the rest of the budget with evenly spaced unflagged indices: `unflagged[i * len(unflagged) // remaining]`.
  - `run_roles(controller: ChatProvider, critic: ChatProvider | None, ctx: AgentContext, settings: RunSettings, record: Callable[[str, dict, str, int], None], stop_requested, think, clock) -> AgentResult`. The record arguments are kind, content, role, and round.
  - Tools, each offered alone so the model must call it:
    - `observe` has the arguments `{assessment: "agree"|"dispute", explanation, citations: [{chunk_id, quote}], fields: [str]}`.
    - `critique` has `{stance, reason, citations}`.
    - `decide` has `{action, reason}`.
  - Steps:
    - kind `"observation"` with role `"observer"` and the content `Observation.model_dump()`, one per packet, written when the packet is done
    - kind `"decision"` with role `"controller"`
    - the controller loop's own steps with role `"controller"`
- Behavior:
  1. Round 1 runs `run_agent` as today. Round n > 1 starts it with a message listing the disputes and the last decision's reason.
  2. If the controller ended without any trial-run rule, it skips the observer and records a decision `stop` with the reason "No rule was trial-run, so there was nothing to observe."
  3. The observer:
     - For each picked packet, it reviews the latest trial verdict of the rule behind each finding. With no findings, it reviews each trial-run rule's latest verdict.
     - It retrieves 4 passages with the query `f"{requirement.title} {rule.title}"`.
     - It calls `observe` with the record's fields.
     - Citations are checked with `cite_chunk`, and they must name one of the retrieved `chunk_id`s. Named fields must exist in the record and must not be None. Otherwise the observation is `unsupported`, with the reason in `explanation`.
  4. The critic, when it's configured, reviews each observation that is a dispute or that is on a flagged packet. On `challenge`, the observer is asked once more with the critique, and the new answer replaces the observation, with the old one kept in `initial`.
  5. The controller calls `decide` once per round. `revise_rule` re-runs the controller loop, and then the observer. `rerun_observer` re-runs only the observer, on the disputed packets. Either one sets `final=True` in the last round. `accept` and `stop` end the run.
  6. Final findings come from the last controller loop that called `finish`.
  7. Stop and the time limit end the run with status `stopped`, and every finished observation stays stored.
  8. Disputes never edit `findings` (D48).

- [ ] **Step 1: Write failing tests.** Use `FakeChatProvider` with scripted turns.
  - `test_pick_packets_flagged_first_then_evenly_spaced`: records with `index` 1..100, `pick_packets(records, flagged=[5, 7], budget=5) == [5, 7, 1, 35, 68]`.
  - `test_observer_dispute_with_verified_citation_keeps_findings`: the findings are unchanged, and there is an observation with `assessment == "dispute"`.
  - `test_observation_with_invalid_quote_is_unsupported`
  - `test_observation_naming_missing_field_is_unsupported`
  - `test_critic_challenge_triggers_one_revision`: `initial` is kept, and there is exactly one more observer call.
  - `test_no_critic_means_no_critique`
  - `test_revise_rule_runs_a_second_round_then_stops_at_limit`: with rounds=2 and both decisions `revise_rule`, the second decision has `final=True` and the controller loop ran twice.
  - `test_junk_tool_calls_degrade_without_failing` (Review focus 5): an observer returns text with no tool call twice and becomes `error`, and a decide with a bad action becomes `stop` with the reason "The controller gave no valid decision." The status is `done`.
  - `test_budget_zero_skips_observer`
  - API tests:
    - `test_agent_run_settings_round_trip`
    - `test_auto_critic_picks_other_family`: `default_critic("ollama:ornith-1.5:35b") == "ollama:qwen3.6:latest"`.
    - `test_rounds_out_of_range_is_422`
    - `test_read_run_has_observations_and_decisions` with the scripted model.
- [ ] **Step 2: Run the tests and confirm they fail.**
- [ ] **Step 3: Implement the code.** `ScriptedChat` reads the offered tool names: `observe` returns `agree`, citing the first passage listed in the prompt with its first sentence as the quote. `critique` returns `uphold`, and `decide` returns `accept`. Each prompt lists the passages as `[chunk_id] text`.
- [ ] **Step 4: Run the full suite and lint, and confirm they pass.**
- [ ] **Step 5: Commit.** Message: `feat: add observer, critic, and controller rounds to agent runs`.

### Task 5: Citation chips and the citation panel

**Files:**
- Create: `src/janett_ai/ui/citations.py`, modeled on `ui/inspector.py`'s panel pattern.
- Modify:
  - `src/janett_ai/ui/client.py`: `spec_page(corpus: str, page: int | str) -> dict`.
  - `src/janett_ai/ui/pages/rules_views.py` and `rules.py`: chips on each rule card.
  - `src/janett_ai/ui/pages/compare_views.py` and `compare.py`: chips beside the AI side's rule.
  - `src/janett_ai/ui/pages/ai_views.py` and `ai.py`: chips in the why chain's rule stage.
- Test: `tests/ui/test_citations.py`

**Interfaces:**
- Consumes: `resolved_citations` on rules (Task 3) and `GET /spec/...`.
- Produces:
  - `citation_chips(prefix: str, citations: list[dict]) -> html.Div`. Each chip shows `label`. A verified chip shows a check icon. An unverified chip shows the reason text, such as "Quote needs the DIS spec". An invalid chip shows a warning style and its reason in `title`.
  - `citation_panel(prefix: str) -> html.Aside`.
  - `highlighted(text: str, start: int | None, end: int | None) -> list` returns the text before, an `html.Mark` with the quote, and the text after.
  - `register_citations(app, client, prefix)`.
  - Clicking a chip opens the panel, which shows the label, the full page text with the quote marked, and a status line. The quote scrolls into view through the existing clientside pattern, or it starts at the top when that pattern isn't available.

- [ ] **Step 1: Write failing tests.**
  - `test_highlight_marks_exact_offsets`
  - `test_unverified_chip_text`
  - `test_panel_opens_with_page_text` with a fake client.
  - `test_rules_card_shows_chips`
  - The existing `test_callbacks.py` rules must pass for the new callbacks.
- [ ] **Step 2: Run the tests and confirm they fail.**
- [ ] **Step 3: Implement the code.** Keep each page's own prefix (`rules-cite`, `compare-cite`, `ai-cite`), so the IDs never clash with the inspector.
- [ ] **Step 4: Run the full suite and lint, and confirm they pass.**
- [ ] **Step 5: Commit.** Message: `feat: show citation chips and a citation panel with the quote highlighted`.

### Task 6: AI analysis lanes, run settings, and inconclusive counts

**Files:**
- Modify:
  - `src/janett_ai/ui/narrate.py`:
    - `WORKFLOW_NODES` becomes capture, skill, controller, rules, observer, approval, verdicts, compare. The controller and observer are `ai` actors. `STAGE_DETAILS` gets entries for both.
    - New `narrate_observation(obs: dict) -> dict` and `narrate_decision(d: dict) -> dict`.
    - `explain_score` mentions `inconclusive` when it's above 0.
  - `src/janett_ai/ui/pages/ai_views.py` and `ai.py`:
    - The lanes, `controller_lane(run)` and `observer_lane(run, capture_id)`.
    - Finding cards show "Disputed on N packets" and the inconclusive status and reason.
    - Score tiles add Inconclusive.
    - The run form adds **Observer packets** (number, 0–50, default 20), **Rounds** (1–3, default 1), and **Critic** (a dropdown: Automatic, None, and the models).
  - `src/janett_ai/ui/client.py`: `start_agent_run(...)` passes the new settings.
  - `src/janett_ai/ui/pages/compare_views.py` and `home.py`: show the inconclusive count when it's above 0.
- Test: updates to `tests/ui/test_pages.py`, `tests/ui/test_narrate.py`, and `tests/ui/test_compare.py`

**Interfaces:**
- Consumes: `observations`, `decisions`, and the settings from `GET /agent-runs/{id}` (Task 4), `citation_chips` (Task 5), `packet_chips` (inspector), and `Finding.status` and `reason` (Task 3).
- Produces:
  - The **Controller** lane: for each round, a "Round N" header, that round's existing narrated steps (`StepTimeline`), and a decision card with the action label and the reason. The action labels are "Accept", "Revise the rule", "Re-run the observer", and "Stop".
  - The **Observer** lane: one card per observation, showing:
    - a packet chip that opens the inspector
    - "Rule says fail", "pass", or "not evaluated"
    - an assessment badge: "Agrees", "Disputes", "Unsupported", or "Error"
    - the explanation, labeled as the model's words
    - citation chips
    - when present, a nested "Critic" block with the stance and reason, and "Revised answer" with the initial assessment
  - While a run is running, both lanes update on the existing interval.

- [ ] **Step 1: Write failing tests.**
  - `test_observer_lane_cards`: a dispute with a critique and a revision shows "Disputes", "Critic", and "Revised answer".
  - `test_controller_lane_rounds_and_decision_reason`
  - `test_finding_card_shows_disputed_count_and_inconclusive_reason`
  - `test_run_form_sends_settings` (client fake records the payload)
  - `test_score_tiles_show_inconclusive`
  - `test_canvas_has_controller_and_observer_nodes`
- [ ] **Step 2: Run the tests and confirm they fail.**
- [ ] **Step 3: Implement the code.**
- [ ] **Step 4: Run the full suite and lint, and confirm they pass.**
- [ ] **Step 5: Commit.** Message: `feat: show controller and observer lanes and run settings on AI analysis`.

### Task 7: Browser tests, docs, and diagrams

**Files:**
- Modify:
  - `tests/e2e/conftest.py`: build the app with `HashEmbedder()`. Seed an invented DIS page into the store, with `replace_spec_pages([(1, "<invented text naming protocol version 7 ...>")], "dis")`, then `index_chunks` and `embed_corpus`. This lets the DIS scripted runs cite.
  - `tests/e2e/test_walkthrough.py` and `test_ipv6.py`
- Create: `tests/e2e/test_roles.py`
- Modify: `README.md`, with the sections "How an agent run works" and "Citations", and the env var `JANETT_EMBED_MODEL`.
- Modify: `docs/architecture/data-model.md`, then render it with `node ~/repos/agentic-os/tools/diagram/diagram.mjs render docs/architecture`.
- Modify: `docs/architecture/containers.md`, with an arrow from the API to Ollama for chat and embeddings.

**Interfaces:**
- Consumes: everything above.

- [ ] **Step 1: Write the e2e tests.**
  - `test_ipv6_run_shows_both_lanes_and_citations`:
    1. Run the IP6.3 hello world with the scripted model.
    2. The Controller lane shows "Round 1" and an "Accept" decision.
    3. The Observer lane has at least one card.
    4. Clicking a citation chip opens the panel with a `mark` element.
  - `test_rules_page_seed_citation_opens_rfc_section`
  - `test_dis_run_without_real_spec_still_finishes`: it uses the invented page and finishes with a status of done.
- [ ] **Step 2: Run the e2e tests.** Run `JANETT_CHROMIUM=/home/martymanny/.cache/ms-playwright/chromium-1254/chrome-linux-arm64/chrome uv run pytest -q -m e2e`. Expected: all pass.
- [ ] **Step 3: Update the README and diagrams, and check them.** Run `node ~/repos/agentic-os/tools/diagram/diagram.mjs check docs/architecture`. Expected: exit code 0.
- [ ] **Step 4: Run the full suite and lint, and confirm they pass.**
- [ ] **Step 5: Commit.** Message: `test: cover roles and citations in the browser; document them`.
