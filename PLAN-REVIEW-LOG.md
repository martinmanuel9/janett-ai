# Plan Review Log: janett-ai slice 6
Started 2026-11-17. MAX_ROUNDS=1.
## Round 1 — Codex (attempt 1, no review)

I couldn’t perform the review: every filesystem read failed before execution with `bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted`. The available GitNexus index also lacks this repository.

I have not read `PLAN.md`, D58–D76, or the implementation, so I cannot responsibly identify concrete flaws or answer the plan’s open questions. No files were modified.

Please restore working read-only access or provide the requested files. The verdict below means approval is withheld pending review; it does **not** claim verified defects in the plan.

VERDICT: REVISE

### Claude's response
Codex's sandbox (bwrap) cannot run on this host, so it read nothing. Resent the same session with the files inlined.

## Round 1 — Codex (attempt 2, files inlined)

The plan has material migration, concurrency, and agent-ordering problems. This review uses the supplied code; the empty Compose and `conftest.py` excerpts leave deployment and fixture behavior unverified.

1. **P1 — Startup can make the SQLite migration impossible (steps 4, 6, 21).** `Store.__init__()` seeds requirements, rules, and skills. Starting the API before importing therefore violates the importer’s empty-target requirement. Importing into the latest schema also requires translating SQLite `manual_flags.note` into `reason` and populating the new verdict/component columns.
   
   **Fix:** Provide a migration-only bootstrap that creates the schema without seeding or background workers, explicitly transforms historical rows into the latest schema, and seeds only after import succeeds.

2. **P1 — “Live SQLite copy” does not establish a lossless cutover (steps 6, 21).** The source uses WAL; copying only `janett.db` can omit committed changes. Reading tables without one source snapshot can mix different database states. Equal row counts do not detect corrupted capture bytes or altered findings.
   
   **Fix:** Quiesce writes for cutover, use SQLite’s backup mechanism or a consistent read snapshot, and verify IDs, relationships, capture hashes, and normalized content before committing the target.

3. **P1 — Skipping the spec index can leave it permanently empty (step 6).** Copying `meta` while skipping indexed data preserves `spec_sha256`, `rfc_sha256`, and `vec:*` markers. The existing RFC indexer is explicitly hash-idempotent, so an unchanged source can be treated as already indexed.
   
   **Fix:** Exclude all derived-index markers from migration and verify that both passage corpora rebuild from their available sources.

4. **P1 — The proposed type mapping incorrectly treats verdict detail as JSON (step 3).** `add_run()` serializes `packets` but stores `v.detail` directly; arbitrary explanatory text is not necessarily valid JSON. Additionally, existing readers call `json.loads()` on fields that psycopg will already decode, and timestamps will become Python datetime objects rather than the promised strings. [Psycopg adaptation documentation](https://www.psycopg.org/psycopg3/docs/basic/adapt.html).
   
   **Fix:** Define a column-by-column mapping, retain `verdicts.detail` as text, use explicit JSON adapters, normalize public return types, and replace SQLite `rowid` ordering with explicit ordinals.

5. **P1 — Transactions do not replace the lock’s concurrency guarantees (step 4).** Concurrent `add_rule()`, `add_skill()`, or `add_agent_step()` calls can choose the same `MAX()+1`. Worse, `edit_rule()` can read a mutable rule, race with approval, then overwrite the newly approved content and reset it to draft.
   
   **Fix:** Serialize version allocation by logical ID, lock the parent run when allocating step numbers, and protect rule/skill lifecycle mutations with row locks or conditional updates that reject stale state.

6. **P1 — A unique running-run constraint does not fix run ownership (open question; API startup).** `agent_lock` and `stop_events` are process-local, while every app instance unconditionally calls `fail_running_agent_runs()`. A second worker can mark another worker’s live run failed and admit a new run; stop requests may reach the wrong worker.
   
   **Fix:** Use a partial unique index for admission and either enforce one API owner process or implement durable ownership, cancellation, and stale-owner recovery.

7. **P1 — The migration advisory lock needs an explicit connection lifetime (step 2).** `pg_advisory_lock` is session-scoped: committing or returning a connection to the pool does not release it. A leaked lock can block future startup indefinitely. Reading the migration ledger before acquiring the lock also permits competing runners to act on stale state. [PostgreSQL locking documentation](https://www.postgresql.org/docs/17/explicit-locking.html).
   
   **Fix:** Run migrations on a dedicated connection, acquire the lock before bootstrap/ledger inspection, release it in `finally`, bound lock waits, and record migration checksums.

8. **P1 — The claim that search callers remain unchanged is false (steps 4–5).** `search.py` imports and catches `sqlite3.Error`; PostgreSQL vector failures will escape the intended keyword fallback. Store search methods also explicitly accept FTS5 expressions, which are not a general input contract for `websearch_to_tsquery`.
   
   **Fix:** Preserve the RRF calculation but migrate query construction and exception handling, with tests for punctuation, phrases, OR queries, and keyword-only fallback.

9. **P1 — Storing a model name does not prevent mixed-model retrieval (steps 3, 5, 8).** The proposed nearest-neighbor SQL lacks corpus/model predicates, and the embedding tables lack stated uniqueness/FK constraints. The old corpus-wide metadata check cannot safely identify individual rows when multiple models coexist. Filtered HNSW searches can also return fewer than `k` rows despite sufficient matches. [pgvector filtering documentation](https://github.com/pgvector/pgvector#filtering).
   
   **Fix:** Add composite embedding keys/FKs, bind the query model and corpus in SQL, and use verified iterative scans or exact filtered search to fill results.

10. **P1 — Re-importing edited text leaves stale embeddings indefinitely (steps 9–10).** “Embed rows that have no vector” misses changes to an existing `(requirement_id, revision)`. An in-flight embedding can also publish old text’s vector after an update. Finally, the supplied background jobs run once at startup, whereas import happens afterward.
    
    **Fix:** Track a hash of embedding input, invalidate changed rows transactionally, condition publication on the hash still matching, and provide a retrying worker that discovers post-startup imports.

11. **P1 — A valid prefix of a failed export can become a successful partial import (step 9).** Nonzero row count and per-line validation do not establish completeness. If the exporter dies after producing valid rows, the importer sees EOF; even shell `pipefail` cannot undo a downstream transaction already committed.
    
    **Fix:** Import atomically and require a terminal manifest containing the expected unique count and digest from the same export snapshot, alongside `pipefail` and `psql -X -v ON_ERROR_STOP=1`.

12. **P1 — Piping the export does not enforce the licensed-text boundary (step 9; D63).** Pydantic validation errors can include the rejected input, so “fails loudly” can write licensed text into terminal captures or container logs outside the database volume. [Pydantic error documentation](https://pydantic.dev/docs/validation/latest/errors/errors/).
    
    **Fix:** Emit only sanitized field locations, row identifiers, and error codes; prohibit payload logging and shell tracing, and verify licensed assets are excluded from build context and test artifacts.

13. **P2 — Revision selection and citation identity are underspecified (steps 8–11).** Re-importing a newer revision retains the older row. Without a current-revision policy, five related results can contain several versions of one requirement. Returning only ID, level, and text also omits the revision and context needed to interpret and reproduce the evidence.
    
    **Fix:** Define the default revision policy, return revision/context/status with stable source identities, record retrieved evidence versions in runs, and explicitly implement D66’s related-requirements cards.

14. **P1 — The manual-verdict invariant conflicts with valid historical data (step 13).** Existing flags can overlap packets and reference different requirements; there is no uniqueness restriction. Simply converting them to fails can violate the new one-verdict-per-packet rule. An API-only check also leaves direct Store callers unconstrained.
    
    **Fix:** Normalize packet verdicts under `UNIQUE(review_id, packet_index)` and retain original flags as linked evidence, preserving all historical reasons and requirement associations.

15. **P1 — Manual validation and scoring leave consequential cases undefined (steps 13–15).** Whitespace can satisfy a naïve nonempty reason check; packet membership and field validity are unspecified. `planted=None` means unknown ground truth, not a clean capture. The shared `Finding` type is also used for agent findings, so adding required manual fields can break old runs or accidentally score passes as flags.
    
    **Fix:** Use a separate manual-verdict model, validate trimmed reasons and capture/requirement membership server-side, and define scoring for unknown truth, duplicate evidence, multiple faults, and unreviewed packets.

16. **P1 — Keeping the slice-5 loop does not implement D72’s policy-before-execution order (step 19).** In the supplied code, `run_agent()` completes trials before `_run_observer()` invokes `_criticize()`. Adding a pre-planning brief leaves that ordering intact; changing component labels cannot create a pre-execution policy check.
    
    **Fix:** Specify and enforce a policy gate for each proposed rule before `trial_run`, while retaining the existing post-execution observation/dispute flow.

17. **P1 — The new BAU phase has no defined failure or budget semantics (step 19).** Retrieval and expectation calls occur outside the currently described control loop. A stalled embedding call can consume the run deadline, and a later-round BAU failure could discard useful findings. A `rerun_observer` round does not call `run_agent()`, so attaching output only to its start message has no effect there.
    
    **Fix:** Integrate the phase into shared deadlines, cancellation, context/tool budgets, and findings-preserving failure handling, with explicit behavior for revise versus observer-only rounds.

18. **P2 — Adding a tool to “every skill” can rewrite approved policy (step 11).** `_seed_skills()` refreshes built-in version 1, but user-created later versions are independent. Updating only built-ins fails the plan’s promise; rewriting all stored approved skills changes historical permissions without a new version.
    
    **Fix:** Define the tool as an explicit versioned platform capability or create new skill versions, and record the effective tool policy for each run.

19. **P2 — The architecture view cannot derive actual activity from the newest completed step (steps 18–20).** During a slow BAU call it may still highlight RAG; after completion it may leave Planning glowing forever. Counts also cannot distinguish started, completed, failed, and skipped work, and historical mapping omits an explicit treatment of unknown step kinds.
    
    **Fix:** Record component start/completion/error events and transitions, clear activity on terminal runs, define count units, and provide a deterministic historical fallback.

20. **P1 — Schema-per-test isolation is incomplete with pooled connections and extensions (step 7).** Setting `search_path` on one connection does not configure the pool’s others or an e2e server process. Installing `vector` inside the first disposable schema can make later schemas unable to resolve it. Daemon workers can also continue writing during schema teardown.
    
    **Fix:** Install extensions once in a stable schema, configure every connection/process explicitly, and stop/join workers and close pools before dropping each test schema.

21. **P1 — Preview isolation depends on details absent from the plan (steps 1, 21).** `-p janett-ai-test` does not isolate a volume declared with a fixed `name: janett-db`; explicit volume names are not project-scoped. The import script’s bare `docker compose exec` can also target the default stack rather than the preview. [Docker volume documentation](https://docs.docker.com/reference/compose-file/volumes/).
    
    **Fix:** Use project-scoped volumes and require explicit destination project/configuration parameters throughout migration and import, checking the destination identity before writes.

22. **P2 — Raw password interpolation can produce an invalid connection URL (step 1).** Password characters such as `@`, `/`, `#`, or `%` need URI encoding; building a URL directly from an arbitrary `.env` password is unsafe.
    
    **Fix:** Construct connection parameters with a proper conninfo builder or percent-encode URI credentials, reject missing passwords, and redact connection strings from errors.

23. **P2 — Studio is not specified as a functioning deployment (step 1).** The standard self-hosted Studio configuration connects to a `postgres-meta` service; merely adding Studio alongside PostgreSQL does not supply that dependency. [Supabase’s Compose configuration](https://raw.githubusercontent.com/supabase/supabase/master/docker/docker-compose.yml).
    
    **Fix:** Define and test a pinned Studio-plus-metadata profile with the required configuration and loopback exposure.

The open questions have these answers:

- **Running-run concurrency:** Use a partial unique index on a constant expression where `status = 'running'`, and translate its specific conflict to HTTP 409. `SELECT … FOR UPDATE` over running rows locks nothing when none exists, and separate Store-method transactions cannot span admission. Resolve ownership as described above.
- **`english` versus `simple`:** Start with `english` for prose, plus exact identifier lookup. Neither `DIS` nor `PDU` appears in PostgreSQL 17’s English stop list; `should` and `not` do. Compare both configurations against representative acronyms, fields, section IDs, and relevance judgments before choosing. [PostgreSQL stop list](https://raw.githubusercontent.com/postgres/postgres/REL_17_STABLE/src/backend/snowball/stopwords/english.stop).
- **Malformed JSON and timestamps:** Preflight the entire snapshot and abort without importing on invalid values. Report table/key/column without payloads. Treat SQLite-generated naïve timestamps as UTC, preserve explicit offsets, and document transformations for missing historical columns; never silently replace malformed data.
- **945-test runtime:** Measure first. Create schemas only for database-dependent tests, install extensions once, and keep pure unit tests independent of database setup. Budget connections across test workers; verify full migration replay separately from any later fixture optimization.
- **Slow database startup:** `depends_on` is insufficient. `pg_isready` establishes server availability, not successful application authentication, completed migrations, or populated indexes. Use bounded connection retries and migration completion before readiness, then expose per-corpus indexing/embedding status and retry failures. [PostgreSQL readiness documentation](https://www.postgresql.org/docs/17/app-pg-isready.html).
- **32K BAU context:** Set a tokenizer-based budget for the entire request, reserving space for instructions, skill, tools, history, and output. Allocate bounded evidence from both corpora, deduplicate it, and cap the expectation response; a document-count limit alone is insufficient.
- **Changing source view:** Export an explicit, versioned column contract with strict validation and unique-key checks. Validate completeness using the export manifest; 942 is the initial expected snapshot, not a permanent invariant.

Before implementation is considered ready, the plan should explicitly require tests for migration from historical schemas, WAL-safe cutover, competing admissions and rule edits, interrupted imports, stale embedding publication, overlapping legacy flags, BAU cancellation/failure, and migration execution from the built image.

VERDICT: REVISE

### Claude's response
Accepted 1–15 and 17–23 as revisions R1–R22. Rejected durable cross-process run ownership (single API process, now a tested invariant). Point 16 (policy gate before execution) goes to the user as an open decision. MAX_ROUNDS=1 reached; not re-submitted.

## Resolution
User chose (a): deterministic Policies gate before trial_run; critic drawn under BAU as Policy check. design.md D70 and D72 updated.
