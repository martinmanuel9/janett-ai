# Slice 6: Postgres, RAG Knowledge, manual verdicts, and the AI Enabler Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move janett-ai to its own Postgres with `pgvector`, import dis-janett's standard requirements as RAG Knowledge, add pass and fail with reasons to manual review, and make the AI capability follow the AI Enabler diagram.

**Architecture:** A `db` Compose service runs `supabase/postgres`. `Store` keeps its public methods but runs on a `psycopg` pool with numbered SQL migrations. The agent run gains a pre-planning phase and per-step components, which a new `ArchitectureCanvas` React component draws live.

**Tech Stack:** Python 3.12, FastAPI, Dash 4.5, `psycopg[binary,pool]` 3, `pgvector` (in the Supabase image), `testcontainers[postgres]`, React 18 and TypeScript for `janett_ui`.

**Spec:** `docs/design.md` decisions D58–D76, and `docs/superpowers/plans/2026-11-17-slice-6-codex-plan.md` revisions R1–R22 (Codex-reviewed; the revisions override PLAN.md's earlier numbered steps). Read both.

## Global Constraints

- Postgres image: `supabase/postgres:17.11.0.006`, in Compose and in tests.
- Embedding dimension: `vector(1024)`; default model `bge-m3`. Another dimension is a startup error naming the model and its dimension.
- Licensed text (the DIS standard and the standard requirements' `text` and `context`) never enters git, the image, logs, test fixtures, or error messages. Test fixtures use invented sentences.
- The API runs as exactly one uvicorn process (no `--workers`).
- Timestamps leave `Store` as UTC strings in the format `YYYY-MM-DD HH:MM:SS`, as SQLite returned them, so API responses don't change.
- Code identifiers (`observe`, `decide`, `critique`, `/ai`, `/runs/{id}`) stay. Only labels change.
- Component names, character for character: `Monitoring`, `RAG Knowledge`, `Behavioral Analysis Unit (BAU)`, `Planning`, `Policies`, `Execution`, `AI Enabler`, `Observer`, `Controller`, `JANETT Module`, `Policy check`, `Not built`.
- Component IDs in code and storage: `monitoring`, `rag`, `bau`, `planning`, `policies`, `execution`.
- Prose (UI copy, docs, errors, commits) follows the Google developer documentation style. Commits are conventional (`feat:` `fix:` `chore:` `docs:` `test:`) and end with:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and `Claude-Session: https://claude.ai/code/session_01WQ3CuGkoCShHztoNzDKyeS`.
- Front end: never edit `src/janett_ui/`; build with `npm --prefix frontend run build`.
- Gates for every task: `uv run ruff check`, `uv run ruff format --check src tests`, `uv run pytest` all pass. Tasks touching UI also pass `JANETT_CHROMIUM=~/.cache/ms-playwright/chromium-1254/chrome-linux-arm64/chrome uv run pytest -m e2e`.

## Review Focus

1. A live database with rows from older slices (missing optional columns, empty notes, overlapping manual flags) must migrate without loss; a reviewer should expect the migration to refuse loudly rather than drop data. Pinned in Task 4.
2. Two requests at once (approve and edit one rule; start two agent runs) must give one success and one `409`, never a silent overwrite. Pinned in Task 2.
3. Search text with punctuation (`§4.6.3`, `"dead reckoning"`, `PDU OR entity`, a lone `-`) must return results or nothing, never a 500. Pinned in Task 3.
4. A run where Ollama's embedder is down must still run, with search falling back to keywords and the pre-planning phase recording an error step. Pinned in Tasks 3 and 13.
5. A manual fail whose reason is only spaces must be refused by the API, not only by the UI. Pinned in Task 9.

---

## Part 1: storage on Postgres

### Task 1: database package, migrations, and the test container

**Files:**
- Create: `src/janett_ai/core/db/__init__.py`, `src/janett_ai/core/db/migrate.py`, `src/janett_ai/core/db/migrations/0001_init.sql`
- Create: `tests/conftest.py` (root), `tests/core/test_db.py`
- Modify: `pyproject.toml` (add `psycopg[binary,pool]>=3.2`; dev group adds `testcontainers[postgres]>=4`)

**Interfaces:**
- Produces:
  - `class DatabaseConfigError(Exception)`, `class MigrationError(Exception)`.
  - `conninfo_from_env(env: Mapping[str, str] = os.environ) -> str`. Uses `JANETT_DATABASE_URL` when set; otherwise builds with `psycopg.conninfo.make_conninfo` from `JANETT_DB_HOST` (default `db`), `JANETT_DB_PORT` (`5432`), `JANETT_DB_NAME` (`postgres`), `JANETT_DB_USER` (`postgres`), `JANETT_DB_PASSWORD` (required: `DatabaseConfigError("JANETT_DB_PASSWORD is required")`).
  - `redact(conninfo: str) -> str`: the conninfo with any password replaced by `***`.
  - `open_pool(conninfo: str, *, search_path: str | None = None, min_size: int = 1, max_size: int = 8) -> psycopg_pool.ConnectionPool`. When `search_path` is set, every connection gets `options=-c search_path=<search_path>`.
  - `apply_migrations(conninfo: str, *, search_path: str | None = None, lock_timeout_s: int = 60) -> list[str]` in `migrate.py`: returns the file names it applied.
  - Root fixtures: `pg_conninfo` (session; one `PostgresContainer("supabase/postgres:17.11.0.006")`), `db_schema` (function; yields `(conninfo, search_path)` where `search_path = "t_<uuid hex>,extensions"`, the schema created before and dropped `CASCADE` after).

- [ ] **Step 1: Write the failing tests** in `tests/core/test_db.py`:
  - `test_conninfo_requires_password`: `conninfo_from_env({})` raises `DatabaseConfigError` with message `"JANETT_DB_PASSWORD is required"`.
  - `test_conninfo_encodes_password`: password `"p@ss/w#rd%"` round-trips: `psycopg.conninfo.conninfo_to_dict(conninfo_from_env({...}))["password"] == "p@ss/w#rd%"`.
  - `test_url_override`: `JANETT_DATABASE_URL` wins over the parts.
  - `test_redact_hides_password`: `"p@ss" not in redact(...)`.
  - `test_migrations_apply_once(db_schema)`: first call returns `["0001_init.sql"]`, second returns `[]`; `schema_migrations` holds one row with a 64-character `sha256`.
  - `test_changed_migration_is_an_error(db_schema, tmp_path, monkeypatch)`: after applying, point `MIGRATIONS_DIR` at a copy whose `0001_init.sql` has an extra comment; `apply_migrations` raises `MigrationError` naming `0001_init.sql`.
  - `test_concurrent_migrations_apply_once(db_schema)`: two threads call `apply_migrations` at once; together they return exactly one `["0001_init.sql"]` and one `[]`.
  - `test_vector_extension_available(db_schema)`: `select '[1,2,3]'::vector` works with the fixture's `search_path`.

- [ ] **Step 2: Run** `uv run pytest tests/core/test_db.py -v`. Expected: FAIL (`ModuleNotFoundError: janett_ai.core.db`).

- [ ] **Step 3: Implement.**
  - `apply_migrations` opens its own connection (not a pool), sets `search_path` when given, sets `lock_timeout`, takes `pg_advisory_lock(hashtext('janett:migrate:' || current_schema()))` before reading `schema_migrations`, applies each unapplied `NNNN_*.sql` in name order in its own transaction, records `(name, sha256, applied)`, and releases the lock in `finally`.
  - `0001_init.sql` starts with `create extension if not exists vector with schema extensions;` and creates every table that `src/janett_ai/core/store.py`'s `_SCHEMA` and its upgrade helpers produce today, in their end state. Column map (R4):
    - `INTEGER PRIMARY KEY` → `bigint generated by default as identity primary key`.
    - JSON stored as text (`captures.planted`, `manual_flags.packets`, `verdicts.packets`, `agent_runs.findings`, `agent_steps.content`, `critiques.remarks`, rule and skill JSON columns) → `jsonb`. `verdicts.detail` stays `text`.
    - `TEXT` timestamps → `timestamptz not null default now()` (nullable where they're nullable today).
    - `think INTEGER` → `boolean`. Capture bytes → `bytea`.
    - `spec_pages` (FTS5) → `spec_pages (corpus text, page text, text text, primary key (corpus, page))`.
    - `spec_chunks` + `chunk_fts` → `spec_chunks` with today's columns plus `embed_hash text not null` and `tsv tsvector generated always as (to_tsvector('english', text)) stored`, GIN index on `tsv`.
    - `vec0` tables → `chunk_embeddings (corpus text, chunk_id text, model text, embed_hash text not null, embedding extensions.vector(1024) not null, primary key (corpus, chunk_id, model), foreign key (corpus, chunk_id) references spec_chunks on delete cascade)`, HNSW index `using hnsw (embedding extensions.vector_cosine_ops)`.
    - `agent_runs` gains `tools jsonb not null default '[]'` (R18) and a partial unique index `on agent_runs ((true)) where status = 'running'` (R6).
    - `schema_migrations (name text primary key, sha256 text not null, applied timestamptz not null default now())` is created by the runner, not the file.
  - Root `conftest.py` fixtures as in Interfaces. The container passes `POSTGRES_PASSWORD`; the Supabase image already has the `extensions` schema.

- [ ] **Step 4: Run** `uv run pytest tests/core/test_db.py -v`. Expected: PASS.

- [ ] **Step 5: Commit** `feat: add the Postgres connection, migrations, and test container`.

### Task 2: `Store` on Postgres

**Files:**
- Modify: `src/janett_ai/core/store.py` (rewrite internals; keep public method names, parameters, and return shapes)
- Modify: every test that builds `Store(path)`: `tests/core/conftest.py`, `tests/core/test_store.py`, `tests/core/test_search.py`, `tests/api/test_app.py`, `tests/e2e/conftest.py`, and any other file `grep -rn "Store(" tests` finds
- Modify: `tests/conftest.py` (add `make_store` and `store` fixtures)
- Test: `tests/core/test_store.py`, `tests/core/test_store_concurrency.py` (new)

**Interfaces:**
- Consumes: Task 1's `open_pool`, `apply_migrations`.
- Produces:
  - `Store(conninfo: str, *, search_path: str | None = None, migrate: bool = True, seed: bool = True)`. Also `Store.migrate() -> list[str]`, `Store.seed() -> None`, `Store.is_empty() -> bool` (true when no user table holds a row), `Store.close()`.
  - `Store.add_agent_run(...)` raises `Conflict("an agent run is already running")` on the partial-index violation.
  - `Store.add_agent_step(run_id, kind, content, role="controller", round=1, component: str | None = None) -> int` (the `component` argument is accepted now and stored from Task 13 on; until then, ignore it).
  - Fixtures: `make_store` (function; a factory that returns a `Store` on a fresh `db_schema`, closed after the test), `store` (one `make_store()`).
  - The e2e `api_url` fixture passes the API thread `JANETT_DATABASE_URL` built from the container plus `options=-c search_path=...`.

- [ ] **Step 1: Convert the tests first.** Replace every `Store(tmp_path / ...)` with the `store` or `make_store` fixture. Tests that reopen the same database (`test_seeds_on_first_open`, the restart test in `test_app.py`) open a second `Store` on the same `(conninfo, search_path)`. Remove assertions that only make sense for SQLite (WAL, file paths, `PRAGMA`).

- [ ] **Step 2: Write the new concurrency tests** in `tests/core/test_store_concurrency.py`:
  - `test_two_rule_versions_get_distinct_numbers(store)`: two threads `add_rule` for the same rule ID at once; versions are `{n, n+1}`.
  - `test_edit_after_approve_conflicts(store)`: a draft rule; thread A approves while thread B edits with the draft's status expected; exactly one succeeds and the other raises `Conflict`; the approved rule's content is unchanged.
  - `test_second_running_run_conflicts(store)`: two threads `add_agent_run` at once; one returns an ID, the other raises `Conflict`.
  - `test_step_numbers_are_unique_under_threads(store)`: 4 threads × 25 `add_agent_step` on one run; steps are exactly `1..100`.
  - `test_timestamps_keep_their_format(store)`: a capture's `created` matches `^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$`.

- [ ] **Step 3: Run** `uv run pytest -x -q`. Expected: FAIL (Store still takes a path).

- [ ] **Step 4: Implement.**
  - Drop `sqlite3`, the lock, and the SQLite-only helpers (`_add_columns`, `_allow_retired`, `_add_spec_corpus`, `_fill_fault_kinds`, `_load_vectors`).
  - Each method runs `with self._pool.connection() as conn, conn.transaction():`. `lastrowid` → `RETURNING id`. `INSERT OR IGNORE` → `ON CONFLICT DO NOTHING`. Write JSON with `psycopg.types.json.Jsonb`; stop calling `json.loads` on `jsonb` reads. Queries that relied on `rowid` order get `ORDER BY id` or the step number.
  - Version allocation (R5): `select pg_advisory_xact_lock(hashtext('rule:' || %s))` (and `'skill:'`) before `max(version) + 1`. `add_agent_step` takes `select ... from agent_runs where id = %s for update` first. `edit_rule`, `set_status`, `set_skill_status` update `where ... and status = %s` with the status they read and raise `Conflict` on zero rows.
  - Timestamps: select them as `to_char(col at time zone 'UTC', 'YYYY-MM-DD HH24:MI:SS')`.
  - The spec and vector methods move to the Postgres tables from Task 1 with the same signatures. `search_spec` and `search_chunks_fts` take plain text and use `websearch_to_tsquery('english', %s)` ranked by `ts_rank_cd` (Task 3 hardens this). `replace_vectors` and `nearest_chunks` bind corpus and model. `replace_chunks` stores `embed_hash = sha256(text)`.

- [ ] **Step 5: Run** `uv run pytest -q` and the e2e suite. Expected: PASS, with the five new tests.

- [ ] **Step 6: Commit** `feat: run the store on Postgres`.

### Task 3: search and the embedding worker on Postgres

**Files:**
- Modify: `src/janett_ai/core/search.py`, `src/janett_ai/core/embeddings.py`, `src/janett_ai/core/store.py`, `src/janett_ai/api/app.py` (startup threads, `/health`, new `POST /embeddings/refresh`)
- Test: `tests/core/test_search.py`, `tests/core/test_embeddings.py`, `tests/api/test_app.py`

**Interfaces:**
- Produces:
  - `Store.pending_embeddings(corpus: str, model: str, limit: int = 64) -> list[tuple[str, str, str]]`: `(key, text, embed_hash)` for rows with no vector for `model` or whose vector's `embed_hash` differs.
  - `Store.publish_embeddings(corpus: str, model: str, rows: list[tuple[str, str, list[float]]]) -> int`: `(key, embed_hash, vector)`; upserts only where the source row's current `embed_hash` still equals the given one; returns rows written.
  - `class EmbeddingWorker(store, embedder, corpora: tuple[str, ...] = ("dis", "ipv6", "standard"), interval_s: float = 60)` with `start()`, `wake()`, `stop(timeout_s: float = 5)`, and `status() -> dict[str, str]` mapping each corpus to `"indexing" | "embedding" | "ready" | "failed"`.
  - `GET /health` → `{"status": "ok", "corpora": {...}}`. `POST /embeddings/refresh` → `202` and wakes the worker.
- Consumes: the `"standard"` corpus arrives in Task 6. Until then, `pending_embeddings` raises `ValueError` for an unknown corpus, and the worker only runs the corpora that `Store.embedding_corpora() -> tuple[str, ...]` lists (`("dis", "ipv6")` now; Task 6 adds `"standard"`).

- [ ] **Step 1: Write the failing tests:**
  - `test_search_handles_punctuation(store)` parametrized over `["§4.6.3", '"dead reckoning"', "PDU OR entity", "-", "", "a:b(c)"]`: `search_passages` returns a list and never raises.
  - `test_search_falls_back_to_keywords_when_embedder_fails(store)`: an embedder whose `embed` raises `EmbeddingError`; results come from keyword search alone.
  - `test_search_catches_database_errors(store, monkeypatch)`: `nearest_chunks` raising `psycopg.errors.InternalError` falls back to keywords.
  - `test_hnsw_matches_exact_search(store)`: 300 random chunks with `HashEmbedder`; top 5 from `nearest_chunks` equals the top 5 from an exact `order by embedding <=> %s` query with `set local enable_indexscan = off`.
  - `test_nearest_filters_model(store)`: vectors for two models; `nearest_chunks` for model A never returns rows stored only for model B.
  - `test_stale_vector_not_published(store)`: take `pending_embeddings`, change the chunk's text (new `embed_hash`), then `publish_embeddings` with the old hash writes `0`.
  - `test_worker_reports_status_and_wakes(store)`: worker with `HashEmbedder` and `interval_s=3600`; `wake()` embeds pending rows within 5 s; `status()["dis"] == "ready"`.
  - `test_health_lists_corpora(client)`: `/health` has `corpora` with keys `dis`, `ipv6`.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** `search.py` catches `psycopg.Error` where it caught `sqlite3.Error`. Keyword search also matches exact IDs: rows whose text contains the query verbatim (`position(lower(%s) in lower(text)) > 0`) rank first. Vector queries run `set local hnsw.iterative_scan = relaxed_order`. Replace the corpus-wide `vec:*` meta markers with `pending_embeddings`; delete `_vector_model`. The API starts one `EmbeddingWorker` after migrations and stops it on shutdown.
- [ ] **Step 4: Run** the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat: search and embed on Postgres, with a refreshable worker`.

### Task 4: `janett migrate-sqlite`

**Files:**
- Create: `src/janett_ai/cli.py`, `src/janett_ai/core/db/from_sqlite.py`, `src/janett_ai/core/db/backfill.py`
- Create: `tests/fixtures/sqlite_slice5.sql` (today's SQLite DDL, copied from `store.py` before Task 2, plus the older `manual_flags`-era columns) and `tests/core/test_from_sqlite.py`
- Modify: `pyproject.toml` (`[project.scripts] janett = "janett_ai.cli:main"`)

**Interfaces:**
- Produces:
  - `migrate_from_sqlite(source: Path, store: Store) -> dict[str, tuple[int, int]]`: per table `(source rows, target rows)`. Raises `MigrationError` with table, key, and column only (no values) on a preflight failure or a verification mismatch.
  - `backfill_manual_verdicts(conn) -> int` and `backfill_step_components(conn) -> int` in `backfill.py`: idempotent. They're stubs returning `0` until Tasks 9 and 13 fill them; `Store.migrate()` calls both after `apply_migrations`.
  - CLI: `janett migrate-sqlite --from PATH`. Prints one line per table, `table: source → target`, and exits 1 on any error.
- [ ] **Step 1: Write the failing tests:**
  - `test_refuses_nonempty_target(make_store, tmp_path)`: a seeded target raises `MigrationError` with `"target database isn't empty"`.
  - `test_copies_every_table_and_keeps_ids(make_store, tmp_path)`: build a SQLite file from `sqlite_slice5.sql` with two captures (IDs 3 and 7), rules in two versions, an agent run with steps, a manual review with two flags; migrate into `Store(..., seed=False)`; IDs, counts, and contents match; `add_capture` afterwards returns ID 8.
  - `test_includes_wal_rows(make_store, tmp_path)`: write a row on a connection in WAL mode and keep it open (no checkpoint); the migrated target has the row.
  - `test_bad_json_aborts_without_values(make_store, tmp_path)`: `agent_steps.content = '{bad'`; `MigrationError` message names `agent_steps`, the key, and `content`, and doesn't contain `{bad`; target stays empty.
  - `test_capture_bytes_verified(make_store, tmp_path, monkeypatch)`: corrupt one capture's bytes during insert (monkeypatch the writer); raises and rolls back.
  - `test_index_markers_not_copied(make_store, tmp_path)`: `meta` rows `spec_sha256`, `rfc_sha256`, `vec:dis` stay behind; other `meta` rows copy.
  - `test_seeds_after_import(make_store, tmp_path)`: after migrating a source without built-in skills, the target has them.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** Open the source with `sqlite3.connect(source).backup(tmp)` into a temp file, then read `tmp` only. Preflight every row first. Copy tables in FK order inside one target transaction, then `setval` each identity sequence to `max(id)`, then verify counts, ID sets, SHA-256 of capture bytes, and a normalized hash (`json.dumps(sort_keys=True)`) of each JSON column, then run the backfills, then commit, then `store.seed()`. SQLite timestamps without an offset are UTC.
- [ ] **Step 4: Run** the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat: migrate a SQLite database into Postgres`.

### Task 5: Compose, startup, and the diagrams for the new storage

**Files:**
- Modify: `compose.yaml`, `Dockerfile` (if it copies anything SQLite-specific), `.env.example`, `src/janett_ai/api/main.py`, `pyproject.toml` (remove `sqlite-vec`), `README.md` (Docker, Models, and a new "Moving from SQLite" section), `docs/architecture/containers.md`, `docs/architecture/data-model.md`
- Test: `tests/test_deploy.py` (new)

**Interfaces:**
- Produces: Compose service `db`; API env `JANETT_DB_HOST=db`, `JANETT_DB_PASSWORD=${JANETT_DB_PASSWORD:?Set JANETT_DB_PASSWORD in .env}`; volume `janett-db` (no `name:` key); profile `studio` with `supabase/studio` and `supabase/postgres-meta`, pinned, Studio on `127.0.0.1:${JANETT_STUDIO_PORT:-55443}`.
- [ ] **Step 1: Write the failing tests** in `tests/test_deploy.py` (parse YAML; no Docker):
  - `test_db_service_pins_image`: `services.db.image == "supabase/postgres:17.11.0.006"` and it has no `ports`.
  - `test_api_waits_for_db`: `services.api.depends_on.db.condition == "service_healthy"`.
  - `test_volumes_are_project_scoped`: no volume under `volumes:` has a `name` key.
  - `test_api_runs_one_process`: neither the Compose `api` command nor the Dockerfile `CMD` contains `--workers`.
  - `test_studio_is_loopback_only`: every published port in profile `studio` starts with `127.0.0.1:`.
  - `test_no_sqlite_vec_dependency`: `sqlite-vec` isn't in `pyproject.toml`.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** `main.py` builds the store from `conninfo_from_env()`, retrying the first connection for up to 60 s, and logs only `redact(...)`. The old `JANETT_DB` path variable becomes `JANETT_SQLITE_PATH`, read only by `migrate-sqlite` (default `/data/janett.db`). Keep the `janett-data` volume mounted so the old file stays as a backup. Update the two diagrams and run `node ~/repos/agentic-os/tools/diagram/diagram.mjs render docs/architecture`.
- [ ] **Step 4: Verify** the stack: `JANETT_IMAGE=janett-ai-test:latest JANETT_UI_PORT=18050 docker compose -p janett-ai-test up -d --build --wait`, then `docker compose -p janett-ai-test exec api python -c "import urllib.request,os; print(urllib.request.urlopen(urllib.request.Request('http://localhost:8000/health', headers={'X-API-Key': os.environ['JANETT_API_KEY']})).read())"`. Expected: `"status": "ok"`. Then `docker compose -p janett-ai-test down` (keep volumes for Task 6).
- [ ] **Step 5: Commit** `feat: run janett-ai on its own Postgres in Compose`.

## Part 2: RAG Knowledge

### Task 6: standard requirements and their import

**Files:**
- Create: `src/janett_ai/core/db/migrations/0002_standard_requirements.sql`, `src/janett_ai/core/standard.py`, `scripts/import-standard-requirements.sh`
- Modify: `src/janett_ai/cli.py`, `src/janett_ai/core/store.py`
- Test: `tests/core/test_standard.py`, `tests/test_import_script.py`

**Interfaces:**
- Produces:
  - Table `standard_requirements (requirement_id text, revision int, text text not null, context text, level text not null check (level in ('shall','should','may')), status text not null, pdu_types int[] not null default '{}', fields text[] not null default '{}', not_checkable boolean not null default false, not_checkable_reason text, embed_hash text not null, imported timestamptz not null default now(), tsv tsvector generated always as (to_tsvector('english', requirement_id || ' ' || text)) stored, primary key (requirement_id, revision))`, GIN on `tsv`; `standard_requirement_embeddings (requirement_id, revision, model, embed_hash, embedding extensions.vector(1024), primary key (requirement_id, revision, model), foreign key ... on delete cascade)` with HNSW; view `standard_requirements_current` (highest revision per ID).
  - `class StandardRequirement(BaseModel)` with the table's fields (except `embed_hash`, `imported`, `tsv`).
  - `class ImportFailure(Exception)`.
  - `manifest_digest(rows: Iterable[StandardRequirement]) -> str`: SHA-256 over `f"{requirement_id}\t{revision}\t{text}\n"` for rows sorted by `(requirement_id, revision)`.
  - `parse_export(lines: Iterable[str]) -> list[StandardRequirement]`: every line is one JSON object; the last must be `{"manifest": true, "count": n, "sha256": s}` and match. Raises `ImportFailure` with only line numbers, `requirement_id` when parsed, and Pydantic error `type` and `loc`.
  - `Store.upsert_standard_requirements(rows: list[StandardRequirement]) -> dict[str, int]`: one transaction; returns counts by `level` and `status`; sets `embed_hash = sha256(text)`; a changed text deletes that row's embeddings.
  - CLI `janett import-requirements -` reads stdin, then best-effort `POST http://localhost:8000/embeddings/refresh` with `JANETT_API_KEY`. It prints counts and `"942 standard requirements imported"` (the number is the real count). Exit 1 on `ImportFailure` or zero rows.
  - Script `scripts/import-standard-requirements.sh [-p PROJECT] [-s SOURCE_CONTAINER]` (defaults `janett-ai`, `dis-janett-db-1`): `set -euo pipefail`, never `set -x`; runs `psql -X -v ON_ERROR_STOP=1 -At` in `begin isolation level repeatable read read only`; exports `row_to_json` of `requirements_current` where `duplicate_of is null`, left-joined to `not_checkable` on `requirement_id` (for `not_checkable` and its `reason`), then the manifest line computed in the same SQL snapshot; pipes into `docker compose -p "$PROJECT" exec -T api janett import-requirements -`. Before writing, it prints the target project and checks that `docker compose -p "$PROJECT" ps api` is running.
- [ ] **Step 1: Write the failing tests** with invented sentences only:
  - `test_parse_accepts_valid_export`, `test_missing_manifest_fails`, `test_count_mismatch_fails`, `test_digest_mismatch_fails`.
  - `test_errors_never_echo_text`: a line with `level: "must"` and text `"SECRET SENTENCE"`; `str(ImportFailure)` doesn't contain `SECRET SENTENCE`.
  - `test_upsert_is_atomic(store)`: a batch with one row violating a constraint writes nothing.
  - `test_reimport_changed_text_drops_vectors(store)`.
  - `test_current_view_picks_highest_revision(store)`.
  - `test_cli_rejects_empty_input` (`main(["import-requirements", "-"])` with empty stdin exits 1).
  - `tests/test_import_script.py`: `bash -n scripts/import-standard-requirements.sh` passes; the script contains `set -euo pipefail`, `ON_ERROR_STOP=1`, `repeatable read`, and no `set -x`.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement**, adding the `"standard"` corpus to `pending_embeddings` and `publish_embeddings` (keys `"{requirement_id}@{revision}"`).
- [ ] **Step 4: Run** the full suite. Expected: PASS.
- [ ] **Step 5: Commit** `feat: import dis-janett's standard requirements`.

### Task 7: search, related requirements, and the agent tool

**Files:**
- Modify: `src/janett_ai/core/search.py`, `src/janett_ai/core/store.py`, `src/janett_ai/core/agent/tools.py`, `src/janett_ai/core/skills.py`, `src/janett_ai/core/agent/loop.py` or wherever the brief is built, `src/janett_ai/api/app.py`
- Test: `tests/core/test_search.py`, `tests/core/test_agent_tools.py`, `tests/api/test_app.py`

**Interfaces:**
- Produces:
  - `search_standard(store, embedder, query: str, *, level: str | None = None, status: str | None = None, k: int = 10) -> list[dict]` with keys `requirement_id`, `revision`, `level`, `status`, `context`, `text`, `pdu_types`, `fields`, `not_checkable`. Hybrid RRF over `standard_requirements_current`; keyword-only without embeddings.
  - `related_standard(store, embedder, requirement: Requirement, k: int = 5) -> list[dict]` (same keys), by the requirement's `title + text` embedding; `[]` without embeddings.
  - `GET /standard-requirements?q=&level=&status=&limit=50&offset=0` → `{"total": int, "rows": [...]}` (no `q`: ordered by `requirement_id`). `GET /requirements/{id}/related?k=5` → list. `GET /passages?corpus=dis|ipv6&q=&k=10` → list of chunks with `chunk_id`, `page`, `text`.
  - `PLATFORM_TOOLS: tuple[str, ...] = ("search_requirements",)` in `skills.py`; `tools_for(skill)` returns the skill's tools plus platform tools; skill validation rejects a platform tool in a skill's list. Tool `search_requirements(query: str, k: int = 5)`, `k` capped at 10.
  - `add_agent_run(..., tools: list[str])` stores the effective tool list.
  - The agent's start message gains a "Related standard requirements" section with up to five `requirement_id` (revision), level, and text, capped at 2,000 characters.
- [ ] **Step 1: Write the failing tests:** `test_search_standard_filters_level_and_status`, `test_search_standard_keyword_only_without_vectors`, `test_related_returns_five`, `test_search_requirements_tool_caps_k` (`k=50` returns at most 10), `test_platform_tool_always_offered` (a skill without it still gets it from `tools_for`), `test_skill_cannot_list_platform_tool`, `test_run_records_effective_tools`, `test_standard_requirements_endpoint_paginates`, `test_brief_lists_related_capped`.
- [ ] **Step 2–4:** run (FAIL), implement, run the full suite (PASS).
- [ ] **Step 5: Commit** `feat: search standard requirements and show related ones`.

### Task 8: the RAG Knowledge page and related requirements on cards

**Files:**
- Create: `src/janett_ai/ui/pages/knowledge.py`, `src/janett_ai/ui/pages/knowledge_views.py`
- Modify: `src/janett_ai/ui/client.py`, `src/janett_ai/ui/shell.py` (route only; the sidebar regroups in Task 11), `src/janett_ai/ui/pages/new_check.py` (requirement cards)
- Test: `tests/ui/test_pages.py`, `tests/ui/test_client.py`, `tests/e2e/test_walkthrough.py`

**Interfaces:**
- Consumes: Task 7's endpoints.
- Produces: page `/knowledge` titled **RAG Knowledge**, tabs **Standard passages** and **Standard requirements** (`?tab=passages|requirements`). The requirements tab is an AG Grid with columns ID, Revision, Level, Status, PDU types, Fields, Text, a search box, and **Level** and **Status** dropdowns. Empty state: "No standard requirements yet. Run `scripts/import-standard-requirements.sh` on the host to import them." Each requirement (use case) card on **New check** shows **Related standard requirements**: up to five IDs, each with its level; the text appears on hover.
- [ ] **Step 1: Write the failing tests:** layout renders both tabs; the empty-state copy appears when `total == 0`; the grid's row data comes from `client.standard_requirements(...)`; a card renders five related IDs; an e2e test opens `/knowledge`, searches, and filters to `shall` with no console errors.
- [ ] **Step 2–4:** run (FAIL), implement, run unit and e2e suites (PASS).
- [ ] **Step 5: Commit** `feat: add the RAG Knowledge page`.

## Part 3: manual verdicts

### Task 9: manual verdicts in the store, API, and score

**Files:**
- Create: `src/janett_ai/core/db/migrations/0003_manual_verdicts.sql`, `src/janett_ai/core/manual.py`
- Modify: `src/janett_ai/core/db/backfill.py` (`backfill_manual_verdicts`), `src/janett_ai/core/store.py`, `src/janett_ai/core/score.py`, `src/janett_ai/api/app.py` (manual reviews and compare)
- Test: `tests/core/test_manual.py`, `tests/core/test_score.py`, `tests/api/test_app.py`

**Interfaces:**
- Produces:
  - Table `manual_verdicts (review_id bigint references manual_reviews on delete cascade, requirement text, packet int, verdict text not null check (verdict in ('pass','fail')), reason text not null default '', field text, primary key (review_id, requirement, packet), check (verdict = 'pass' or length(btrim(reason)) > 0))`. `manual_flags` stays as the read-only source record.
  - `backfill_manual_verdicts(conn) -> int`: for each `manual_flags` row whose review has no `manual_verdicts`, one `fail` row per packet; reason is the note, or `"No reason recorded"` when empty; flags naming the same requirement and packet join their notes with `"; "`.
  - `class ManualVerdict(BaseModel)`: `requirement: str`, `packets: list[int] = Field(min_length=1)`, `verdict: Literal["pass", "fail"]`, `reason: str = ""`, `field: str | None = None`. A validator trims `reason`; a `fail` with an empty trimmed reason raises `"A fail needs a reason."`.
  - `RequirementScore` gains `passed_clean: int = 0` (passes on packets with no planted fault) and `passed_faulty: int = 0` (passes on planted packets). `score_manual(verdicts: list[ManualVerdict], info: dict) -> list[RequirementScore] | None`: fails score through today's `findings_score` path; passes fill the two counts; `None` without ground truth.
  - `POST /captures/{id}/manual-reviews` body `{"seconds": int, "verdicts": [ManualVerdict]}`. The old `flags` body is still accepted and stored as fails. `422` when a packet isn't in the capture, a field isn't one of the requirement's fields, or one packet gets two verdicts for one requirement. `GET /manual-reviews/{id}` returns `verdicts` (grouped back into `ManualVerdict` objects by requirement, verdict, reason, and field) plus `flags` for older clients.
  - Compare responses add `manual_reason` per packet (fail reasons) beside the agent's reason.
- [ ] **Step 1: Write the failing tests:** `test_fail_needs_reason` (reason `"   "` → 422 from the API, and the model raises), `test_pass_note_optional`, `test_packet_outside_capture_422`, `test_unknown_field_422`, `test_duplicate_packet_verdict_422`, `test_backfill_merges_overlapping_flags` (two flags, same requirement and packet 4, notes `"a"` and `""` → one fail with reason `"a; No reason recorded"`), `test_backfill_is_idempotent`, `test_score_counts_passes` (planted packets `{2, 5}`; pass on 3 and 5, fail on 2 → detected 1, `passed_clean` 1, `passed_faulty` 1), `test_no_ground_truth_no_score`, `test_compare_shows_manual_reason`, `test_old_flags_body_still_works`.
- [ ] **Step 2–4:** run (FAIL), implement, run the full suite (PASS).
- [ ] **Step 5: Commit** `feat: store manual pass and fail verdicts with reasons`.

### Task 10: Pass and Fail on the Manual review page

**Files:**
- Modify: `src/janett_ai/ui/pages/manual.py`, `src/janett_ai/ui/pages/compare_views.py`, `src/janett_ai/ui/client.py`
- Test: `tests/ui/test_manual.py`, `tests/ui/test_pages.py`, `tests/ui/test_compare.py`, `tests/e2e/test_walkthrough.py`

**Interfaces:**
- Consumes: Task 9's request and response shapes.
- Produces:
  - **Pass** and **Fail** buttons replace **Add flag**. **Fail** is disabled until the reason input has non-space text. The reason input's placeholder reads "Reason (required for a fail)". A **Field** dropdown (optional) lists the chosen requirement's fields.
  - The grid's new **Verdict** column shows `Pass`, `Fail`, or blank, and updates as verdicts are added or removed.
  - Each verdict chip shows the verdict, requirement, packets, field when set, and reason.
  - **Compare** shows "Your reason:" with the manual reason under the agent's reason on a packet both flagged.
- [ ] **Step 1: Write the failing tests:** `add_verdict` helpers (rename `add_flag`) reject a fail with a blank reason with the message "Add a reason for the fail."; the Fail button's `disabled` is true for `"  "`; the grid's Verdict column values; the submitted body uses `verdicts`; e2e: mark packet 2 Fail with a reason and packet 3 Pass, submit, and see the score and "Your reason:" on Compare.
- [ ] **Step 2–4:** run (FAIL), implement, run unit and e2e suites (PASS).
- [ ] **Step 5: Commit** `feat: mark packets pass or fail with a reason`.

## Part 4: the diagram's names

### Task 11: labels, sidebar, Policies page, and the AI Enabler diagram

**Files:**
- Modify: `src/janett_ai/ui/shell.py`, `src/janett_ai/ui/narrate.py`, `src/janett_ai/ui/pages/ai.py`, `src/janett_ai/ui/pages/ai_views.py`, `src/janett_ai/ui/pages/home.py`, `src/janett_ai/ui/pages/skills.py`, `src/janett_ai/ui/pages/rules.py`, `README.md`
- Create: `src/janett_ai/ui/pages/policies.py`, `docs/architecture/ai-enabler.md`
- Add to git: `requirements/architecture.png`
- Test: `tests/ui/test_pages.py`, `tests/ui/test_narrate.py`, `tests/e2e/*`

**Interfaces:**
- Produces:
  - `NAV_GROUPS: list[tuple[str, list[tuple[str, str]]]]` in `shell.py`: `("JANETT Module", [("Home", "/"), ("New check", "/new"), ("Captures", "/captures"), ("Manual review", "/manual"), ("Compare", "/compare")])`, `("AI Enabler", [("AI Enabler", "/ai"), ("RAG Knowledge", "/knowledge"), ("Policies", "/policies")])`. `NAV` stays as the flattened list.
  - `/policies?tab=skills|rules` renders today's Skills and Rules layouts in two tabs, with their callbacks unchanged. `/skills` and `/rules` (with any query string) redirect to `/policies?tab=skills` and `/policies?tab=rules`, keeping the other query parameters.
  - Labels: "AI analysis" → "AI Enabler" everywhere in UI copy; the run page's lanes read **Controller** (subtitle "Planning, Policies, and Execution") and **Observer** (subtitle "Monitoring, RAG Knowledge, and Behavioral Analysis Unit (BAU)"); the critic block reads **Policy check**.
  - `docs/architecture/ai-enabler.md`: a `flowchart LR` with a `JANETT Module` subgraph of all six services (the four not built labeled `... (not built)`), an `Observer` subgraph (Monitoring, RAG Knowledge, Behavioral Analysis Unit (BAU)) and a `Controller` subgraph (Planning, Policies, Execution), arrows as in `requirements/architecture.png`. Render with `node ~/repos/agentic-os/tools/diagram/diagram.mjs render docs/architecture` and look at the PNG.
- [ ] **Step 1: Write the failing tests:** the sidebar renders both headings in order; `/skills?skill=x` redirects to `/policies?tab=skills&skill=x`; the run page contains "Behavioral Analysis Unit (BAU)" and "Policy check" and not "AI analysis"; `grep -rn "AI analysis" src/janett_ai/ui` is empty (a test reads the files).
- [ ] **Step 2–4:** run (FAIL), implement, run unit and e2e suites (PASS).
- [ ] **Step 5: Commit** `feat: name the AI capability after the AI Enabler diagram`.

## Part 5: the run follows the diagram

### Task 12: component tags and the Policies gate record

**Files:**
- Create: `src/janett_ai/core/db/migrations/0004_step_components.sql`, `src/janett_ai/core/agent/components.py`
- Modify: `src/janett_ai/core/db/backfill.py` (`backfill_step_components`), `src/janett_ai/core/store.py`, `src/janett_ai/core/agent/loop.py`, `src/janett_ai/core/agent/roles.py`, `src/janett_ai/api/app.py` (steps carry `component`)
- Test: `tests/core/test_components.py`, `tests/core/test_agent_loop.py`, `tests/core/test_roles.py`

**Interfaces:**
- Produces:
  - Column `agent_steps.component text` with a check against the six IDs.
  - `COMPONENTS: tuple[str, ...] = ("monitoring", "rag", "bau", "planning", "policies", "execution")`; `COMPONENT_LABELS: dict[str, str]` with the exact names from Global Constraints.
  - `component_for(kind: str, content: dict, role: str) -> str`: tool steps by tool name (`list_requirements`, `capture_summary`, `query_packets` → `monitoring`; `search_spec`, `search_requirements` → `rag`; `propose_rule` → `planning`; `trial_run`, `finish` → `execution`); `policy_check` → `policies`; `observation` → `bau`; `model`, `decision` → `planning`; `component_start`, `component_end`, `component_error` → `content["component"]`; anything else → `planning`.
  - After every `propose_rule` tool call, the loop records a `policy_check` step: `{"rule_id": str | None, "passed": bool, "problems": list[str]}`, from the tool result (a result with `error` fails).
  - `record(kind, content, role, round)` callers are unchanged; the store derives `component` with `component_for` when none is given. `backfill_step_components` fills `NULL` components on old rows the same way.
- [ ] **Step 1: Write the failing tests:** a parametrized table test for `component_for` covering every row above; `test_policy_check_recorded_after_propose_rule` (scripted model proposes one bad and one good rule → two `policy_check` steps, `passed` false then true); `test_backfill_fills_old_steps`; `test_api_steps_have_component`.
- [ ] **Step 2–4:** run (FAIL), implement, run the full suite (PASS).
- [ ] **Step 5: Commit** `feat: tag each agent step with its AI Enabler component`.

### Task 13: the pre-planning phase

**Files:**
- Create: `src/janett_ai/core/agent/preplan.py`
- Modify: `src/janett_ai/core/agent/roles.py`, `src/janett_ai/testing.py` (scripted demo answers the expectation turn), `src/janett_ai/ui/narrate.py` (stage copy)
- Test: `tests/core/test_preplan.py`, `tests/core/test_roles.py`, `tests/api/test_agent_runs.py`

**Interfaces:**
- Consumes: Task 12's `component_start`/`component_end`/`component_error` kinds; Task 7's `search_standard`.
- Produces:
  - `pre_plan(model: ChatProvider, ctx: AgentContext, record: Callable[[str, dict], None], halted: Callable[[], str | None], think: bool) -> str | None`. In order:
    1. **Monitoring:** `call_tool(ctx, "capture_summary", {})`; no model call.
    2. **RAG Knowledge:** `search_passages` for the requirement's `title + text` (k=5) and `search_standard` (k=5), deduplicated, cut to `EVIDENCE_CHARS = 8000` (about 2,000 tokens at 4 characters per token).
    3. **BAU:** one model call, no tools, with `EXPECT_PROMPT` asking what compliant and noncompliant packets look like for this requirement, citing the retrieved passages; the answer is cut to `EXPECTATION_CHARS = 1600`.
    Each part records `component_start`, its content step, then `component_end`; an exception records `component_error` with the message and the phase continues without that part. Returns the brief text (summary, evidence IDs, expectation) or `None` when every part failed. Checks `halted()` before each part and returns early with what it has.
  - `run_roles` calls `pre_plan` only when `run_agent` will run (the first round and `revise_rule` rounds) and adds the brief to the start message.
  - Execution steps get `component_start`/`component_end` around each `trial_run`, and the observer round gets them around BAU's reviews.
- [ ] **Step 1: Write the failing tests:** `test_preplan_order` (steps' components in order `monitoring`, `rag`, `bau`); `test_preplan_survives_embedder_down` (embedder raises; a `component_error` for `rag`, keyword evidence still present or the phase continues; BAU still runs); `test_preplan_stops_when_halted`; `test_evidence_is_capped` (100 long passages → brief evidence ≤ 8000 characters); `test_rerun_observer_round_skips_preplan`; `test_bau_failure_keeps_findings` (a later round's expectation call raises; earlier findings survive in the result).
- [ ] **Step 2–4:** run (FAIL), implement, run the full suite and the e2e suite (PASS).
- [ ] **Step 5: Commit** `feat: run each round's Monitoring, RAG Knowledge, and BAU phase before Planning`.

### Task 14: `ArchitectureCanvas`

**Files:**
- Create: `frontend/src/lib/components/ArchitectureCanvas.tsx`
- Modify: `frontend/src/lib/index.ts` (export), `src/janett_ai/ui/pages/ai_views.py`, `src/janett_ai/ui/pages/ai.py`, `src/janett_ai/ui/pages/home.py`, `src/janett_ai/ui/narrate.py` (counts and units)
- Test: `tests/ui/test_janett_ui.py`, `tests/ui/test_pages.py`, `tests/ui/test_narrate.py`, `tests/e2e/test_roles.py`

**Interfaces:**
- Consumes: Task 12's `component` on each step and the `component_start`/`component_end` kinds.
- Produces:
  - React props: `id: string`, `active: string | null` (a component ID), `previous: string | null` (the component the run came from, for the beam), `done: string[]`, `failed: string[]`, `counts: Record<string, string>` (label suffix such as `"6 lookups"`), `selected: string | null`, `setProps`.
  - Fixed layout like `requirements/architecture.png`: **JANETT Module** box on the left with six services, four greyed with a **Not built** tag (Data Management Service, Data Logger Service, Event Alert Service, Inter Protocol Transformation Service); dashed **Observer** box (Monitoring, RAG Knowledge, Behavioral Analysis Unit (BAU)) above dashed **Controller** box (Planning, Policies, Execution); the two-way link between them; arrows JANETT → Observer and Controller → JANETT. Respects `prefers-reduced-motion` like `WorkflowCanvas`. Each component is a button with `aria-pressed` for `selected`.
  - `canvas_state(steps: list[dict], status: str) -> dict` in `narrate.py`: `active` is the component with a `component_start` and no later `component_end` (`None` when the run isn't `running`); `done`, `failed` from ends and errors; `counts` with units: Monitoring "N reads", RAG Knowledge "N lookups", BAU "N reviews", Planning "N drafts", Policies "N checks", Execution "N trial runs".
  - The run page replaces `WorkflowCanvas` with `ArchitectureCanvas`; selecting a component filters the step timeline to steps with that `component` (selecting it again clears the filter). Home shows the same canvas with no run state.
- [ ] **Step 1: Write the failing tests:** `canvas_state` cases (running with an open start → active; finished → `active is None`; error → in `failed`; counts and units); the component is registered in `janett_ui`; the run page has `ArchitectureCanvas` and no `WorkflowCanvas`; selecting `rag` filters the timeline to RAG steps; e2e: a scripted run shows each component's count after it finishes, with no console errors.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement**, then `npm --prefix frontend run build`.
- [ ] **Step 4: Run** unit and e2e suites. Expected: PASS.
- [ ] **Step 5: Commit** `feat: draw agent runs on the AI Enabler architecture`.

---

## After the last task (controller, not a subagent)

1. Final whole-branch review.
2. Preview stack: copy the live SQLite file out of `janett-ai_janett-data`, start `-p janett-ai-test` on port 18050 with the DIS PDF mounted, run `janett migrate-sqlite`, run `scripts/import-standard-requirements.sh -p janett-ai-test`, wait for `/health` to show every corpus `ready`, run one live agent run on `ornith-1.5:35b-32k`, and walk every page with Playwright.
3. Report to the user and wait for a merge request.
