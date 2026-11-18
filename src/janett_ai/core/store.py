"""Postgres persistence for captures, rules, runs, verdicts, and agent runs.

A connection pool serves all callers, so the API's worker threads share one `Store`. Each method takes a connection,
runs in its own transaction, and returns it.
"""

import hashlib
import re
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from janett_ai.core.agent.components import component_for
from janett_ai.core.chunks import Chunk
from janett_ai.core.db import open_pool, session_options
from janett_ai.core.db.backfill import backfill_manual_verdicts, backfill_step_components
from janett_ai.core.db.migrate import apply_migrations
from janett_ai.core.generate import PlantedFault
from janett_ai.core.ipv6.csv_import import Labels
from janett_ai.core.manual import ManualVerdict
from janett_ai.core.records import Protocol
from janett_ai.core.requirements import load_requirements
from janett_ai.core.rules.model import Rule, Verdict, load_seed_rules
from janett_ai.core.score import Finding
from janett_ai.core.skills import Skill, load_builtin_skills, parse_skill, render_skill
from janett_ai.core.standard import StandardRequirement

# The fixed width of `chunk_embeddings.embedding`.
EMBED_DIM = 1024

# Each status's only allowed next status. `retired` is terminal.
_NEXT_STATUS = {"draft": "reviewed", "reviewed": "approved", "approved": "retired"}
_FROZEN = ("approved", "retired")

_RUNNING_INDEX = "agent_runs_one_running"
_CHUNK_COLUMNS = "c.corpus, c.chunk_id, c.page, c.passage, c.start, c.end_, c.text"


def _ts(column: str) -> str:
    """Selects a `timestamptz` column as a UTC `YYYY-MM-DD HH:MM:SS` string, as SQLite returned it."""
    name = column.rsplit(".", 1)[-1]
    return f"to_char({column} at time zone 'UTC', 'YYYY-MM-DD HH24:MI:SS') AS {name}"


_AGENT_RUN_COLUMNS = (
    "id, capture_id, requirement_id, skill_name, skill_version, model, think, status, findings, summary, error, "
    f"{_ts('created')}, {_ts('finished')}, seconds, observer_budget, rounds, critic_model, tools, "
    "observer_model, style_name, style_version"
)


_STANDARD_COLUMNS = (
    "c.requirement_id, c.revision, c.level, c.status, c.context, c.text, c.pdu_types, c.fields, c.not_checkable"
)


def _standard_filter(level: str | None, status: str | None) -> tuple[str, tuple]:
    """Returns a WHERE clause over alias `c` and its arguments."""
    clauses, args = [], []
    for column, value in (("level", level), ("status", status)):
        if value is not None:
            clauses.append(f"c.{column} = %s")
            args.append(value)
    return ("WHERE " + " AND ".join(clauses) if clauses else ""), tuple(args)


# Corpora whose passages get vectors. "standard" is the imported requirements, keyed `{requirement_id}@{revision}`.
_EMBEDDING_CORPORA = ("dis", "ipv6", "standard")

# Sorts numeric page labels (DIS pages) by number and leaves other labels to their text order.
_PAGE_ORDER = "(CASE WHEN {p} ~ '^[0-9]+$' THEN {p}::bigint END), {p} COLLATE \"C\""


class Conflict(Exception):
    """Raised when a change breaks the draft, reviewed, approved, retired lifecycle, or races another change."""


class Store:
    """Persists everything the workbench keeps. Safe to share between threads."""

    def __init__(
        self, conninfo: str, *, search_path: str | None = None, migrate: bool = True, seed: bool = True
    ) -> None:
        self._conninfo = conninfo
        self._search_path = search_path
        # pgvector ships with the database. Tests turn this off to check the keyword-only fallback.
        self.vectors_available = True
        if migrate:
            self.migrate()
        self._pool = open_pool(conninfo, search_path=search_path)
        if seed:
            try:
                self.seed()
            except BaseException:
                self._pool.close()
                raise

    @property
    def search_path(self) -> str | None:
        """The `search_path` every connection sets, or None for the server's default."""
        return self._search_path

    def migrate(self) -> list[str]:
        """Applies the unapplied migrations, runs the backfills, and returns the names of the migrations it applied."""
        applied = apply_migrations(self._conninfo, search_path=self._search_path)
        options = session_options(self._conninfo, self._search_path)
        # The connection's context commits on a clean exit and rolls back on an error.
        with psycopg.connect(self._conninfo, options=options) as conn:
            backfill_manual_verdicts(conn)
            backfill_step_components(conn)
        return applied

    def seed(self) -> None:
        """Adds the seed requirements, seed rules, and built-in skills that have no row yet."""
        with self._tx() as conn:
            self._seed(conn)
            self._seed_skills(conn)

    def is_empty(self) -> bool:
        """Returns True when no user table holds a row. Seeded rows count."""
        with self._tx() as conn:
            names = [
                r["table_name"]
                for r in conn.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema() "
                    "AND table_type = 'BASE TABLE' AND table_name <> 'schema_migrations'"
                )
            ]
            for name in names:
                query = sql.SQL("SELECT EXISTS (SELECT 1 FROM {}) AS found").format(sql.Identifier(name))
                if conn.execute(query).fetchone()["found"]:
                    return False
        return True

    def close(self) -> None:
        """Closes the connection pool."""
        self._pool.close()

    @contextmanager
    def _tx(self) -> Iterator[psycopg.Connection]:
        """Yields a pooled connection inside a transaction. Rows come back as dicts."""
        with self._pool.connection() as conn:
            conn.row_factory = dict_row  # type: ignore[assignment]
            with conn.transaction():
                yield conn

    def _seed(self, conn: psycopg.Connection) -> None:
        """Adds each seed requirement and seed rule ID that has no row yet.

        A rule ID that has any row, even a retired or edited one, is left alone.
        The one exception: a stored seed rule with the shipped version and no citations gains the shipped
        citations. Its status and other fields stay.
        """
        conn.cursor().executemany(
            "INSERT INTO requirements (id, grp, title, text, drafting) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (id) DO NOTHING",
            [(r.id, r.group, r.title, r.text, r.drafting) for r in load_requirements()],
        )
        for rule in load_seed_rules():
            if conn.execute("SELECT 1 FROM rules WHERE id = %s", (rule.id,)).fetchone() is None:
                self._insert_rule(conn, rule.model_copy(update={"status": "approved"}), if_absent=True)
                continue
            row = conn.execute(
                "SELECT body FROM rules WHERE id = %s AND version = %s AND author = 'seed'", (rule.id, rule.version)
            ).fetchone()
            body = row["body"] if row else None
            if body is not None and not body.get("citations") and rule.citations:
                body["citations"] = [c.model_dump(mode="json") for c in rule.citations]
                conn.execute(
                    "UPDATE rules SET body = %s WHERE id = %s AND version = %s", (Jsonb(body), rule.id, rule.version)
                )

    def _seed_skills(self, conn: psycopg.Connection) -> None:
        """Adds each built-in skill that has no row yet as approved version 1, and refreshes the rest.

        Version 1 is always the built-in text, and user edits are later versions. A stored version 1 whose body
        differs from the shipped text gains the shipped text and keeps its status, so an upgraded database runs
        the current instructions.
        """
        for skill in load_builtin_skills():
            body = render_skill(skill)
            row = conn.execute("SELECT body FROM skills WHERE name = %s AND version = 1", (skill.name,)).fetchone()
            if row is not None:
                if row["body"] != body:
                    conn.execute("UPDATE skills SET body = %s WHERE name = %s AND version = 1", (body, skill.name))
            elif conn.execute("SELECT 1 FROM skills WHERE name = %s", (skill.name,)).fetchone() is None:
                conn.execute(
                    "INSERT INTO skills (name, version, status, body) VALUES (%s, 1, 'approved', %s) "
                    "ON CONFLICT DO NOTHING",
                    (skill.name, body),
                )

    def _insert_rule(self, conn: psycopg.Connection, rule: Rule, *, if_absent: bool = False) -> None:
        conn.execute(
            "INSERT INTO rules (id, version, status, author, body) VALUES (%s, %s, %s, %s, %s)"
            + (" ON CONFLICT DO NOTHING" if if_absent else ""),
            (rule.id, rule.version, rule.status, rule.author, Jsonb(rule.model_dump(mode="json"))),
        )

    def _next_version(self, conn: psycopg.Connection, rule_id: str) -> int:
        """Returns the next version of `rule_id`, holding a lock on that ID until the transaction ends."""
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('rule:' || %s))", (rule_id,))
        row = conn.execute("SELECT max(version) AS v FROM rules WHERE id = %s", (rule_id,)).fetchone()
        return (row["v"] or 0) + 1

    def _rule(self, conn: psycopg.Connection, rule_id: str, version: int) -> Rule:
        row = conn.execute(
            "SELECT body, status FROM rules WHERE id = %s AND version = %s", (rule_id, version)
        ).fetchone()
        if row is None:
            raise KeyError(f"no rule {rule_id} version {version}")
        return _to_rule(row)

    # Meta

    def get_meta(self, key: str) -> str | None:
        """Returns the stored value for `key`, or None."""
        with self._tx() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = %s", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        """Stores `value` under `key`, replacing any earlier value."""
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO meta (key, value) VALUES (%s, %s) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    # Spec pages

    def replace_spec_pages(self, pages: list[tuple[int | str, str]], corpus: str = "dis") -> None:
        """Replaces the indexed pages of one `corpus` with `pages`, given as (page label, text).

        A DIS page label is a 1-based page number. An IPv6 label is a section such as `"8200 §3"`.
        """
        with self._tx() as conn:
            conn.execute("DELETE FROM spec_pages WHERE corpus = %s", (corpus,))
            conn.cursor().executemany(
                "INSERT INTO spec_pages (corpus, page, text) VALUES (%s, %s, %s)",
                [(corpus, str(page), text) for page, text in pages],
            )

    def search_spec(self, match: str, k: int, corpus: str = "dis") -> list[tuple[int | str, str]]:
        """Returns up to `k` (page label, text) rows of `corpus` that match the search text `match`, best first."""
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT page, text FROM spec_pages, websearch_to_tsquery('english', %s) q "
                "WHERE corpus = %s AND to_tsvector('english', text) @@ q "
                f"ORDER BY ts_rank_cd(to_tsvector('english', text), q) DESC, {_PAGE_ORDER.format(p='page')} LIMIT %s",
                (match, corpus, k),
            ).fetchall()
        return [(_page_label(corpus, r["page"]), r["text"]) for r in rows]

    def spec_page_count(self, corpus: str = "dis") -> int:
        """Returns the number of indexed pages in `corpus`."""
        with self._tx() as conn:
            row = conn.execute("SELECT count(*) AS n FROM spec_pages WHERE corpus = %s", (corpus,)).fetchone()
        return int(row["n"])

    def spec_pages(self, corpus: str) -> list[int | str]:
        """Returns the page labels of `corpus` in page order: by number, then by section number."""
        with self._tx() as conn:
            rows = conn.execute("SELECT page FROM spec_pages WHERE corpus = %s", (corpus,)).fetchall()
        return sorted((_page_label(corpus, r["page"]) for r in rows), key=lambda p: _page_key(corpus, p))

    def spec_page(self, corpus: str, page: int | str) -> str | None:
        """Returns the full text of one page or section, or None when it isn't indexed."""
        with self._tx() as conn:
            row = conn.execute(
                "SELECT text FROM spec_pages WHERE corpus = %s AND page = %s", (corpus, str(page))
            ).fetchone()
        return None if row is None else row["text"]

    # Spec passages

    def replace_chunks(self, corpus: str, chunks: list[Chunk]) -> None:
        """Replaces the stored passages of one `corpus` with `chunks`, dropping their vectors."""
        with self._tx() as conn:
            conn.execute("DELETE FROM spec_chunks WHERE corpus = %s", (corpus,))  # cascades to chunk_embeddings
            conn.cursor().executemany(
                "INSERT INTO spec_chunks (corpus, chunk_id, page, passage, start, end_, text, embed_hash) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (c.corpus, c.chunk_id, str(c.page), c.passage, c.start, c.end, c.text, _sha256(c.text))
                    for c in chunks
                ],
            )

    def corpus_chunks(self, corpus: str) -> list[Chunk]:
        """Returns every passage of `corpus` in page order, then passage order."""
        with self._tx() as conn:
            rows = conn.execute(f"SELECT {_CHUNK_COLUMNS} FROM spec_chunks c WHERE corpus = %s", (corpus,)).fetchall()
        chunks = [_to_chunk(r) for r in rows]
        return sorted(chunks, key=lambda c: (_page_key(corpus, c.page), c.passage))

    def chunk(self, corpus: str, chunk_id: str) -> Chunk | None:
        """Returns one passage, or None when `chunk_id` isn't stored."""
        with self._tx() as conn:
            row = conn.execute(
                f"SELECT {_CHUNK_COLUMNS} FROM spec_chunks c WHERE corpus = %s AND chunk_id = %s", (corpus, chunk_id)
            ).fetchone()
        return None if row is None else _to_chunk(row)

    def chunks_on_page(self, corpus: str, page: int | str) -> list[Chunk]:
        """Returns the passages of one page or section in order."""
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT {_CHUNK_COLUMNS} FROM spec_chunks c WHERE corpus = %s AND page = %s ORDER BY passage",
                (corpus, str(page)),
            ).fetchall()
        return [_to_chunk(r) for r in rows]

    def search_chunks_fts(self, match: str, k: int, corpus: str) -> list[Chunk]:
        """Returns up to `k` passages of `corpus` that match the search text `match`, best first."""
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT {_CHUNK_COLUMNS} FROM spec_chunks c, websearch_to_tsquery('english', %s) q "
                "WHERE c.corpus = %s AND c.tsv @@ q "
                f"ORDER BY ts_rank_cd(c.tsv, q) DESC, {_PAGE_ORDER.format(p='c.page')}, c.passage LIMIT %s",
                (match, corpus, k),
            ).fetchall()
        return [_to_chunk(r) for r in rows]

    def chunks_containing(self, text: str, k: int, corpus: str) -> list[Chunk]:
        """Returns up to `k` passages of `corpus` whose text contains `text` verbatim, ignoring case."""
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT {_CHUNK_COLUMNS} FROM spec_chunks c "
                "WHERE c.corpus = %s AND position(lower(%s) in lower(c.text)) > 0 "
                f"ORDER BY {_PAGE_ORDER.format(p='c.page')}, c.passage LIMIT %s",
                (corpus, text, k),
            ).fetchall()
        return [_to_chunk(r) for r in rows]

    def chunk_count(self, corpus: str) -> int:
        """Returns the number of stored passages in `corpus`. For `standard`, the number of requirement revisions."""
        with self._tx() as conn:
            if corpus == "standard":
                return int(conn.execute("SELECT count(*) AS n FROM standard_requirements").fetchone()["n"])
            row = conn.execute("SELECT count(*) AS n FROM spec_chunks WHERE corpus = %s", (corpus,)).fetchone()
        return int(row["n"])

    # Passage vectors

    def replace_vectors(self, corpus: str, dim: int, rows: list[tuple[str, list[float]]], *, model: str) -> None:
        """Replaces the `model` vectors of `corpus` with `rows` of (chunk ID, vector).

        Raises `ValueError` unless `dim` is `EMBED_DIM`. Chunk IDs that aren't stored are skipped.
        """
        if dim != EMBED_DIM:
            raise ValueError(f"the embedding model {model} has {dim} dimensions; the store needs {EMBED_DIM}")
        with self._tx() as conn:
            conn.execute("DELETE FROM chunk_embeddings WHERE corpus = %s AND model = %s", (corpus, model))
            conn.cursor().executemany(
                "INSERT INTO chunk_embeddings (corpus, chunk_id, model, embed_hash, embedding) "
                "SELECT corpus, chunk_id, %s, embed_hash, %s::extensions.vector FROM spec_chunks "
                "WHERE corpus = %s AND chunk_id = %s",
                [(model, _vector_text(vector), corpus, chunk_id) for chunk_id, vector in rows],
            )

    def embedding_corpora(self) -> tuple[str, ...]:
        """Returns the corpora whose passages get vectors."""
        return _EMBEDDING_CORPORA

    def pending_embeddings(self, corpus: str, model: str, limit: int = 64) -> list[tuple[str, str, str]]:
        """Returns up to `limit` (chunk ID, text, embed hash) rows of `corpus` that need a `model` vector.

        A row needs one when it has none for `model`, or when its vector came from different text.
        Raises `ValueError` for a corpus that gets no vectors.
        """
        if corpus not in _EMBEDDING_CORPORA:
            raise ValueError(f"no embeddings for corpus {corpus!r}")
        with self._tx() as conn:
            if corpus == "standard":
                rows = conn.execute(
                    "SELECT r.requirement_id || '@' || r.revision AS key, r.text, r.embed_hash "
                    "FROM standard_requirements r LEFT JOIN standard_requirement_embeddings e "
                    "ON e.requirement_id = r.requirement_id AND e.revision = r.revision AND e.model = %s "
                    "WHERE e.requirement_id IS NULL OR e.embed_hash <> r.embed_hash "
                    'ORDER BY r.requirement_id COLLATE "C", r.revision LIMIT %s',
                    (model, limit),
                ).fetchall()
                return [(r["key"], r["text"], r["embed_hash"]) for r in rows]
            rows = conn.execute(
                "SELECT c.chunk_id, c.text, c.embed_hash FROM spec_chunks c "
                "LEFT JOIN chunk_embeddings e ON e.corpus = c.corpus AND e.chunk_id = c.chunk_id AND e.model = %s "
                "WHERE c.corpus = %s AND (e.chunk_id IS NULL OR e.embed_hash <> c.embed_hash) "
                f"ORDER BY {_PAGE_ORDER.format(p='c.page')}, c.passage LIMIT %s",
                (model, corpus, limit),
            ).fetchall()
        return [(r["chunk_id"], r["text"], r["embed_hash"]) for r in rows]

    def publish_embeddings(self, corpus: str, model: str, rows: list[tuple[str, str, list[float]]]) -> int:
        """Stores `model` vectors given as (chunk ID, embed hash, vector) and returns how many it wrote.

        Skips a row whose passage changed since its hash was read, so a stale vector never lands.
        Raises `ValueError` when a vector isn't `EMBED_DIM` long.
        """
        for _, _, vector in rows:
            if len(vector) != EMBED_DIM:
                raise ValueError(f"the embedding model {model} has {len(vector)} dimensions; need {EMBED_DIM}")
        written = 0
        with self._tx() as conn:
            for chunk_id, embed_hash, vector in rows:
                if corpus == "standard":
                    requirement_id, _, revision = chunk_id.rpartition("@")
                    cursor = conn.execute(
                        "INSERT INTO standard_requirement_embeddings "
                        "(requirement_id, revision, model, embed_hash, embedding) "
                        "SELECT requirement_id, revision, %s, embed_hash, %s::extensions.vector "
                        "FROM standard_requirements WHERE requirement_id = %s AND revision = %s AND embed_hash = %s "
                        "ON CONFLICT (requirement_id, revision, model) "
                        "DO UPDATE SET embed_hash = excluded.embed_hash, embedding = excluded.embedding",
                        (model, _vector_text(vector), requirement_id, int(revision), embed_hash),
                    )
                    written += cursor.rowcount
                    continue
                cursor = conn.execute(
                    "INSERT INTO chunk_embeddings (corpus, chunk_id, model, embed_hash, embedding) "
                    "SELECT corpus, chunk_id, %s, embed_hash, %s::extensions.vector FROM spec_chunks "
                    "WHERE corpus = %s AND chunk_id = %s AND embed_hash = %s "
                    "ON CONFLICT (corpus, chunk_id, model) "
                    "DO UPDATE SET embed_hash = excluded.embed_hash, embedding = excluded.embedding",
                    (model, _vector_text(vector), corpus, chunk_id, embed_hash),
                )
                written += cursor.rowcount
        return written

    def upsert_standard_requirements(self, rows: list[StandardRequirement]) -> dict[str, int]:
        """Writes `rows` in one transaction and returns the counts by `level` and by `status`.

        A row is matched by ID and revision. A changed text deletes that row's vectors. Any failure writes nothing.
        """
        with self._tx() as conn:
            for r in rows:
                digest = _sha256(r.text)
                conn.execute(
                    "DELETE FROM standard_requirement_embeddings e USING standard_requirements s "
                    "WHERE e.requirement_id = s.requirement_id AND e.revision = s.revision "
                    "AND s.requirement_id = %s AND s.revision = %s AND s.embed_hash <> %s",
                    (r.requirement_id, r.revision, digest),
                )
                conn.execute(
                    "INSERT INTO standard_requirements (requirement_id, revision, text, context, level, status, "
                    "pdu_types, fields, not_checkable, not_checkable_reason, embed_hash) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (requirement_id, revision) DO UPDATE SET text = excluded.text, "
                    "context = excluded.context, level = excluded.level, status = excluded.status, "
                    "pdu_types = excluded.pdu_types, fields = excluded.fields, "
                    "not_checkable = excluded.not_checkable, not_checkable_reason = excluded.not_checkable_reason, "
                    "embed_hash = excluded.embed_hash, imported = now()",
                    (
                        r.requirement_id,
                        r.revision,
                        r.text,
                        r.context,
                        r.level,
                        r.status,
                        r.pdu_types,
                        r.fields,
                        r.not_checkable,
                        r.not_checkable_reason,
                        digest,
                    ),
                )
        counts: dict[str, int] = {}
        for key in ("level", "status"):
            for value in {getattr(r, key) for r in rows}:
                counts[f"{key}:{value}"] = sum(1 for r in rows if getattr(r, key) == value)
        return counts

    def vector_count(self, corpus: str, model: str | None = None) -> int:
        """Returns how many passages of `corpus` have a vector, from `model` when it is set."""
        with self._tx() as conn:
            if corpus == "standard":
                row = conn.execute(
                    "SELECT count(*) AS n FROM standard_requirement_embeddings WHERE (%s::text IS NULL OR model = %s)",
                    (model, model),
                ).fetchone()
                return int(row["n"])
            row = conn.execute(
                "SELECT count(*) AS n FROM chunk_embeddings WHERE corpus = %s AND (%s::text IS NULL OR model = %s)",
                (corpus, model, model),
            ).fetchone()
        return int(row["n"])

    def nearest_chunks(self, corpus: str, vector: list[float], k: int, *, model: str) -> list[Chunk]:
        """Returns the `k` passages of `corpus` whose `model` vectors are nearest to `vector`, closest first."""
        with self._tx() as conn:
            conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")  # keeps the model filter from starving k
            rows = conn.execute(
                "WITH near AS MATERIALIZED ("
                "  SELECT e.corpus, e.chunk_id, e.embedding OPERATOR(extensions.<=>) %s::extensions.vector AS dist "
                "  FROM chunk_embeddings e WHERE e.corpus = %s AND e.model = %s ORDER BY dist LIMIT %s) "
                f"SELECT {_CHUNK_COLUMNS} FROM near n "
                "JOIN spec_chunks c ON c.corpus = n.corpus AND c.chunk_id = n.chunk_id "
                'ORDER BY n.dist, c.chunk_id COLLATE "C"',
                (_vector_text(vector), corpus, model, k),
            ).fetchall()
        return [_to_chunk(r) for r in rows]

    # Standard requirements

    def standard_requirements(
        self, *, level: str | None = None, status: str | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[int, list[dict]]:
        """Returns the number of current standard requirements that match the filters, and one page of them by ID."""
        where, args = _standard_filter(level, status)
        with self._tx() as conn:
            total = conn.execute(f"SELECT count(*) AS n FROM standard_requirements_current c {where}", args).fetchone()
            rows = conn.execute(
                f"SELECT {_STANDARD_COLUMNS} FROM standard_requirements_current c {where} "
                'ORDER BY c.requirement_id COLLATE "C" LIMIT %s OFFSET %s',
                (*args, limit, offset),
            ).fetchall()
        return int(total["n"]), rows

    def search_standard_fts(
        self, query: str, words: list[str], k: int, level: str | None, status: str | None
    ) -> list[dict]:
        """Returns up to `k` current standard requirements by keyword, best first.

        Rows that contain `query` verbatim, such as an exact ID, come first. Then come rows that match any of `words`.
        """
        where, args = _standard_filter(level, status)
        joiner = "AND" if where else "WHERE"
        match = " OR ".join(f'"{w}"' for w in words)
        with self._tx() as conn:
            exact = conn.execute(
                f"SELECT {_STANDARD_COLUMNS} FROM standard_requirements_current c {where} {joiner} "
                "position(lower(%s) in lower(c.requirement_id || ' ' || c.text)) > 0 "
                'ORDER BY c.requirement_id COLLATE "C" LIMIT %s',
                (*args, query, k),
            ).fetchall()
            fuzzy = conn.execute(
                f"SELECT {_STANDARD_COLUMNS} FROM standard_requirements_current c, "
                f"websearch_to_tsquery('english', %s) q {where} {joiner} c.tsv @@ q "
                'ORDER BY ts_rank_cd(c.tsv, q) DESC, c.requirement_id COLLATE "C" LIMIT %s',
                (match, *args, k),
            ).fetchall()
        seen = {r["requirement_id"] for r in exact}
        return [*exact, *(r for r in fuzzy if r["requirement_id"] not in seen)][:k]

    def nearest_standard(
        self, vector: list[float], k: int, *, model: str, level: str | None = None, status: str | None = None
    ) -> list[dict]:
        """Returns the `k` current standard requirements whose `model` vectors are nearest, closest first."""
        where, args = _standard_filter(level, status)
        with self._tx() as conn:
            conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
            return conn.execute(
                "WITH near AS MATERIALIZED ("
                "  SELECT c.requirement_id, c.revision, "
                "    e.embedding OPERATOR(extensions.<=>) %s::extensions.vector AS dist "
                "  FROM standard_requirement_embeddings e "
                "  JOIN standard_requirements_current c ON c.requirement_id = e.requirement_id "
                f"    AND c.revision = e.revision {where.replace('WHERE', 'AND', 1) if where else ''} "
                "  WHERE e.model = %s ORDER BY dist LIMIT %s) "
                f"SELECT {_STANDARD_COLUMNS} FROM near n "
                "JOIN standard_requirements_current c ON c.requirement_id = n.requirement_id "
                'ORDER BY n.dist, c.requirement_id COLLATE "C"',
                (_vector_text(vector), *args, model, k),
            ).fetchall()

    # Captures

    def add_capture(
        self,
        name: str,
        pcap: bytes,
        planted: list[PlantedFault] | None,
        *,
        protocol: Protocol = "dis",
        format: str = "pcap",
        labels: Labels | None = None,
        packets: int | None = None,
    ) -> int:
        """Stores a capture and returns its ID.

        `pcap` holds the uploaded bytes, whether `format` is `"pcap"` or `"csv"`.
        Ground truth is `planted` faults, `labels` from a CSV, or neither.
        `packets` is the count of records of `protocol`, so listings never parse the bytes.
        """
        planted_json = None if planted is None else Jsonb([p.model_dump(mode="json") for p in planted])
        labels_json = None if labels is None else Jsonb(labels.model_dump(mode="json"))
        kinds_json = None if planted is None else Jsonb(_fault_kinds(planted))
        with self._tx() as conn:
            row = conn.execute(
                "INSERT INTO captures (name, pcap, planted, protocol, format, labels, packets, fault_kinds) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (name, pcap, planted_json, protocol, format, labels_json, packets, kinds_json),
            ).fetchone()
        return int(row["id"])

    def capture(self, capture_id: int) -> tuple[str, bytes, list[PlantedFault] | None]:
        """Returns the name, pcap bytes, and planted faults of a capture."""
        with self._tx() as conn:
            row = conn.execute("SELECT name, pcap, planted FROM captures WHERE id = %s", (capture_id,)).fetchone()
        if row is None:
            raise KeyError(f"no capture {capture_id}")
        return row["name"], bytes(row["pcap"]), _planted(row["planted"])

    def capture_row(self, capture_id: int) -> dict:
        """Returns a capture as `{name, pcap, planted, protocol, format, labels}`."""
        return self._capture(capture_id, with_bytes=True)

    def capture_info(self, capture_id: int) -> dict:
        """Returns `capture_row` without the `pcap` bytes."""
        return self._capture(capture_id, with_bytes=False)

    def _capture(self, capture_id: int, with_bytes: bool) -> dict:
        columns = "name, planted, protocol, format, labels" + (", pcap" if with_bytes else "")
        with self._tx() as conn:
            row = conn.execute(f"SELECT {columns} FROM captures WHERE id = %s", (capture_id,)).fetchone()
        if row is None:
            raise KeyError(f"no capture {capture_id}")
        info = {
            "name": row["name"],
            "planted": _planted(row["planted"]),
            "protocol": row["protocol"],
            "format": row["format"],
            "labels": _labels(row["labels"]),
        }
        return {**info, "pcap": bytes(row["pcap"])} if with_bytes else info

    def planted(self, capture_id: int) -> list[PlantedFault] | None:
        """Returns a capture's planted faults without loading its pcap bytes."""
        with self._tx() as conn:
            row = conn.execute("SELECT planted FROM captures WHERE id = %s", (capture_id,)).fetchone()
        if row is None:
            raise KeyError(f"no capture {capture_id}")
        return _planted(row["planted"])

    def uncounted_captures(self) -> list[int]:
        """Returns the IDs of captures whose packet count isn't stored yet, such as those from slice 3."""
        with self._tx() as conn:
            return [r["id"] for r in conn.execute("SELECT id FROM captures WHERE packets IS NULL ORDER BY id")]

    def set_capture_packets(self, capture_id: int, packets: int) -> None:
        """Stores a capture's packet count."""
        with self._tx() as conn:
            conn.execute("UPDATE captures SET packets = %s WHERE id = %s", (packets, capture_id))

    def captures(self) -> list[dict]:
        """Lists captures without their bytes, oldest first, and never parses them.

        Each item has `id`, `name`, `created`, `size`, `protocol`, `format`, `packets`, `has_planted`,
        `labeled`, and `fault_kinds`, the distinct planted fault names in order.
        """
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT id, name, {_ts('created')}, length(pcap) AS size, planted IS NOT NULL AS has_planted, "
                "protocol, format, labels IS NOT NULL AS labeled, packets, fault_kinds FROM captures ORDER BY id"
            ).fetchall()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "created": r["created"],
                "size": r["size"],
                "protocol": r["protocol"],
                "format": r["format"],
                "packets": r["packets"] or 0,
                "has_planted": r["has_planted"],
                "labeled": r["labeled"],
                "fault_kinds": r["fault_kinds"] or [],
            }
            for r in rows
        ]

    # Manual reviews

    def add_manual_review(self, capture_id: int, seconds: int, verdicts: list[ManualVerdict]) -> int:
        """Stores a manual review of a capture with one verdict row per packet and returns its ID.

        Raises `psycopg.errors.UniqueViolation` when two verdicts name the same requirement and packet.
        """
        with self._tx() as conn:
            review_id = conn.execute(
                "INSERT INTO manual_reviews (capture_id, seconds) VALUES (%s, %s) RETURNING id", (capture_id, seconds)
            ).fetchone()["id"]
            conn.cursor().executemany(
                "INSERT INTO manual_verdicts (review_id, requirement, packet, verdict, reason, field) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                [(review_id, v.requirement, p, v.verdict, v.reason, v.field) for v in verdicts for p in v.packets],
            )
        return int(review_id)

    def manual_review(self, review_id: int) -> dict:
        """Returns a manual review as `{id, capture_id, seconds, submitted, verdicts, flags}`.

        `verdicts` groups the rows back into `ManualVerdict`s by requirement, verdict, reason, and field.
        `flags` holds the fails as `Finding`s, for older clients.
        """
        with self._tx() as conn:
            head = conn.execute(
                f"SELECT id, capture_id, seconds, {_ts('submitted')} FROM manual_reviews WHERE id = %s", (review_id,)
            ).fetchone()
            if head is None:
                raise KeyError(f"no manual review {review_id}")
            rows = conn.execute(
                "SELECT requirement, packet, verdict, reason, field FROM manual_verdicts WHERE review_id = %s "
                "ORDER BY requirement, packet",
                (review_id,),
            ).fetchall()
        groups: dict[tuple, list[int]] = {}
        for r in rows:
            groups.setdefault((r["requirement"], r["verdict"], r["reason"], r["field"]), []).append(r["packet"])
        verdicts = [
            ManualVerdict(requirement=req, packets=packets, verdict=verdict, reason=reason, field=field)
            for (req, verdict, reason, field), packets in groups.items()
        ]
        flags = [
            Finding(requirement=v.requirement, packets=v.packets, note=v.reason)
            for v in verdicts
            if v.verdict == "fail"
        ]
        return {**head, "verdicts": verdicts, "flags": flags}

    def manual_reviews(self, capture_id: int | None = None) -> list[dict]:
        """Lists manual reviews with `flag_count` (the fails, grouped by requirement, reason, and field) and no flags, newest first, optionally for one capture."""
        query = (
            f"SELECT m.id, m.capture_id, m.seconds, {_ts('m.submitted')}, "
            "(SELECT count(DISTINCT (v.requirement, v.reason, coalesce(v.field, ''))) FROM manual_verdicts v "
            "WHERE v.review_id = m.id AND v.verdict = 'fail') AS flag_count FROM manual_reviews m"
        )
        args: tuple = ()
        if capture_id is not None:
            query += " WHERE m.capture_id = %s"
            args = (capture_id,)
        with self._tx() as conn:
            return conn.execute(query + " ORDER BY m.id DESC", args).fetchall()

    # Rules

    def add_rule(self, rule: Rule) -> Rule:
        """Stores `rule` as a draft with the next version for its ID."""
        with self._tx() as conn:
            new = rule.model_copy(update={"status": "draft", "version": self._next_version(conn, rule.id)})
            self._insert_rule(conn, new)
        return new

    def set_status(self, rule_id: str, version: int, status: str) -> Rule:
        """Moves a rule one step along draft, reviewed, approved, retired.

        Raises `Conflict` for any other move, or when another change moved the rule first.
        """
        with self._tx() as conn:
            rule = self._rule(conn, rule_id, version)
            if _NEXT_STATUS.get(rule.status) != status:
                raise Conflict(f"cannot move {rule_id} v{version} from {rule.status} to {status}")
            changed = conn.execute(
                "UPDATE rules SET status = %s WHERE id = %s AND version = %s AND status = %s",
                (status, rule_id, version, rule.status),
            ).rowcount
            if not changed:
                raise Conflict(f"{rule_id} v{version} changed while moving it to {status}")
            return rule.model_copy(update={"status": status})

    def edit_rule(self, rule_id: str, version: int, rule: Rule) -> Rule:
        """Replaces a draft or reviewed rule's content, or adds a new draft version of an approved or retired one.

        Raises `Conflict` when another change moved the rule between the read and the write.
        """
        with self._tx() as conn:
            current = self._rule(conn, rule_id, version)
            if current.status in _FROZEN:
                new = rule.model_copy(
                    update={"id": rule_id, "status": "draft", "version": self._next_version(conn, rule_id)}
                )
                self._insert_rule(conn, new)
                return new
            new = rule.model_copy(update={"id": rule_id, "status": "draft", "version": version})
            changed = conn.execute(
                "UPDATE rules SET status = %s, author = %s, body = %s WHERE id = %s AND version = %s AND status = %s",
                (new.status, new.author, Jsonb(new.model_dump(mode="json")), rule_id, version, current.status),
            ).rowcount
            if not changed:
                raise Conflict(f"{rule_id} v{version} changed while it was being edited")
            return new

    def rules(self, status: str | None = None) -> list[Rule]:
        """Lists every rule version, optionally only those with `status`."""
        query = "SELECT body, status FROM rules"
        args: tuple = ()
        if status is not None:
            query += " WHERE status = %s"
            args = (status,)
        with self._tx() as conn:
            rows = conn.execute(query + ' ORDER BY id COLLATE "C", version', args).fetchall()
        return [_to_rule(r) for r in rows]

    def approved_rules(self, protocol: Protocol) -> list[Rule]:
        """Returns the latest approved version of each `protocol` rule ID that isn't retired.

        A rule ID whose latest approved or retired version is retired is left out,
        so retiring it never brings back an older approved version.
        """
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT body, status FROM rules r WHERE status = 'approved' "
                "AND version = (SELECT max(version) FROM rules WHERE id = r.id AND status IN ('approved', 'retired')) "
                'ORDER BY id COLLATE "C"'
            ).fetchall()
        return [rule for rule in map(_to_rule, rows) if rule.protocol == protocol]

    # Skills

    def add_skill(self, skill: Skill) -> int:
        """Stores `skill` as a draft with the next version for its name and returns the version."""
        with self._tx() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('skill:' || %s))", (skill.name,))
            row = conn.execute("SELECT max(version) AS v FROM skills WHERE name = %s", (skill.name,)).fetchone()
            version = (row["v"] or 0) + 1
            conn.execute(
                "INSERT INTO skills (name, version, status, body) VALUES (%s, %s, 'draft', %s)",
                (skill.name, version, render_skill(skill)),
            )
        return version

    def skill(self, name: str, version: int) -> dict:
        """Returns a skill version as `{name, version, status, text, skill}`."""
        with self._tx() as conn:
            row = conn.execute(
                "SELECT status, body FROM skills WHERE name = %s AND version = %s", (name, version)
            ).fetchone()
        if row is None:
            raise KeyError(f"no skill {name} version {version}")
        return {
            "name": name,
            "version": version,
            "status": row["status"],
            "text": row["body"],
            "skill": parse_skill(row["body"]),
        }

    def skills(self) -> list[dict]:
        """Lists every skill version as `{name, version, status, skill}`, ordered by name and version."""
        with self._tx() as conn:
            rows = conn.execute(
                'SELECT name, version, status, body FROM skills ORDER BY name COLLATE "C", version'
            ).fetchall()
        return [
            {"name": r["name"], "version": r["version"], "status": r["status"], "skill": parse_skill(r["body"])}
            for r in rows
        ]

    def set_skill_status(self, name: str, version: int, status: str) -> dict:
        """Moves a skill one step along draft, reviewed, approved, retired.

        Raises `Conflict` for any other move, or when another change moved the skill first.
        """
        with self._tx() as conn:
            row = conn.execute(
                "SELECT status, body FROM skills WHERE name = %s AND version = %s", (name, version)
            ).fetchone()
            if row is None:
                raise KeyError(f"no skill {name} version {version}")
            if _NEXT_STATUS.get(row["status"]) != status:
                raise Conflict(f"cannot move skill {name} v{version} from {row['status']} to {status}")
            changed = conn.execute(
                "UPDATE skills SET status = %s WHERE name = %s AND version = %s AND status = %s",
                (status, name, version, row["status"]),
            ).rowcount
            if not changed:
                raise Conflict(f"skill {name} v{version} changed while moving it to {status}")
            return {
                "name": name,
                "version": version,
                "status": status,
                "text": row["body"],
                "skill": parse_skill(row["body"]),
            }

    def approved_skill_for(self, requirement_id: str) -> tuple[Skill, int] | None:
        """Returns the approved skill that covers a requirement, with its version.

        Each skill name counts at its highest approved version. The first covering name wins.
        """
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT version, body FROM skills s WHERE status = 'approved' "
                "AND version = (SELECT max(version) FROM skills WHERE name = s.name AND status IN ('approved', 'retired')) "
                'ORDER BY name COLLATE "C"'
            ).fetchall()
        for row in rows:
            skill = parse_skill(row["body"])
            if requirement_id in skill.covers:
                return skill, row["version"]
        return None

    def approved_style(self) -> tuple[Skill, int] | None:
        """Returns the approved style skill that every role reads, with its version, or None (D85).

        Each skill name counts at its highest approved version. The first style skill by name wins.
        """
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT version, body FROM skills s WHERE status = 'approved' "
                "AND version = (SELECT max(version) FROM skills WHERE name = s.name AND status IN ('approved', 'retired')) "
                'ORDER BY name COLLATE "C"'
            ).fetchall()
        for row in rows:
            skill = parse_skill(row["body"])
            if skill.kind == "style":
                return skill, row["version"]
        return None

    # Agent runs

    def add_agent_run(
        self,
        capture_id: int,
        requirement_id: str,
        skill_name: str,
        skill_version: int,
        model: str,
        think: bool,
        observer_budget: int = 8,
        rounds: int = 1,
        critic_model: str | None = None,
        tools: list[str] | None = None,
        observer_model: str | None = None,
        style_name: str | None = None,
        style_version: int | None = None,
    ) -> int:
        """Stores a new agent run with status `running` and returns its ID. `tools` is its effective tool list.

        Raises `Conflict` when another run is already running.
        """
        try:
            with self._tx() as conn:
                row = conn.execute(
                    "INSERT INTO agent_runs (capture_id, requirement_id, skill_name, skill_version, model, think, "
                    "status, observer_budget, rounds, critic_model, tools, observer_model, style_name, style_version) "
                    "VALUES (%s, %s, %s, %s, %s, %s, 'running', %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                    (
                        capture_id,
                        requirement_id,
                        skill_name,
                        skill_version,
                        model,
                        think,
                        observer_budget,
                        rounds,
                        critic_model,
                        Jsonb(tools or []),
                        observer_model,
                        style_name,
                        style_version,
                    ),
                ).fetchone()
        except psycopg.errors.UniqueViolation as exc:
            if exc.diag.constraint_name == _RUNNING_INDEX:
                raise Conflict("an agent run is already running") from exc
            raise
        return int(row["id"])

    def add_agent_step(
        self,
        run_id: int,
        kind: str,
        content: dict,
        role: str = "controller",
        round: int = 1,
        component: str | None = None,
    ) -> int:
        """Appends one step to an agent run's trace and returns its number, starting at 1.

        `role` is the agent role that took the step, and `round` is the controller round it belongs to.
        `component` is one of `COMPONENTS`; when it is `None`, `component_for` derives it from the step.
        """
        with self._tx() as conn:
            # Locking the run serializes concurrent appends, so each step number is used once.
            if conn.execute("SELECT id FROM agent_runs WHERE id = %s FOR UPDATE", (run_id,)).fetchone() is None:
                raise KeyError(f"no agent run {run_id}")
            row = conn.execute("SELECT max(step) AS s FROM agent_steps WHERE run_id = %s", (run_id,)).fetchone()
            step = (row["s"] or 0) + 1
            conn.execute(
                "INSERT INTO agent_steps (run_id, step, kind, content, role, round, component) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (run_id, step, kind, Jsonb(content), role, round, component or component_for(kind, content, role)),
            )
        return step

    def finish_agent_run(
        self, run_id: int, status: str, findings: list[Finding], summary: str, error: str | None, seconds: float
    ) -> None:
        """Records how an agent run ended."""
        with self._tx() as conn:
            conn.execute(
                "UPDATE agent_runs SET status = %s, findings = %s, summary = %s, error = %s, seconds = %s, "
                "finished = now() WHERE id = %s",
                (status, Jsonb([f.model_dump() for f in findings]), summary, error, seconds, run_id),
            )

    def agent_run(self, run_id: int) -> dict:
        """Returns an agent run with its `steps`; `findings` is a list of finding dicts, or None while running."""
        with self._tx() as conn:
            head = conn.execute(f"SELECT {_AGENT_RUN_COLUMNS} FROM agent_runs WHERE id = %s", (run_id,)).fetchone()
            if head is None:
                raise KeyError(f"no agent run {run_id}")
            steps = conn.execute(
                "SELECT step, kind, content, role, round, component FROM agent_steps WHERE run_id = %s ORDER BY step",
                (run_id,),
            ).fetchall()
        return {**head, "steps": steps}

    def agent_runs(self, capture_id: int | None = None, limit: int | None = None) -> list[dict]:
        """Lists agent runs without their steps, newest first, optionally for one capture and at most `limit`."""
        query = f"SELECT {_AGENT_RUN_COLUMNS} FROM agent_runs"
        args: tuple = ()
        if capture_id is not None:
            query += " WHERE capture_id = %s"
            args = (capture_id,)
        query += " ORDER BY id DESC"
        if limit is not None:
            query += " LIMIT %s"
            args += (limit,)
        with self._tx() as conn:
            return conn.execute(query, args).fetchall()

    def running_agent_run(self) -> int | None:
        """Returns the ID of the agent run that is running, or None."""
        with self._tx() as conn:
            row = conn.execute("SELECT id FROM agent_runs WHERE status = 'running' LIMIT 1").fetchone()
        return row["id"] if row else None

    def fail_running_agent_runs(self, reason: str) -> int:
        """Marks every running agent run as failed with `reason` and returns how many changed."""
        with self._tx() as conn:
            return conn.execute(
                "UPDATE agent_runs SET status = 'failed', error = %s, finished = now() WHERE status = 'running'",
                (reason,),
            ).rowcount

    # Runs

    def add_run(self, capture_id: int, verdicts: list[Verdict]) -> int:
        """Stores a run of rules over a capture and returns its ID."""
        with self._tx() as conn:
            run_id = conn.execute("INSERT INTO runs (capture_id) VALUES (%s) RETURNING id", (capture_id,)).fetchone()[
                "id"
            ]
            conn.cursor().executemany(
                "INSERT INTO verdicts "
                "(run_id, rule_id, rule_version, outcome, checked, failed, packets, detail, not_evaluated) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (
                        run_id,
                        v.rule_id,
                        v.rule_version,
                        v.outcome,
                        v.checked,
                        v.failed,
                        Jsonb(v.packets),
                        v.detail,
                        v.not_evaluated,
                    )
                    for v in verdicts
                ],
            )
        return int(run_id)

    def run(self, run_id: int) -> dict:
        """Returns a run as `{id, capture_id, created, verdicts}`."""
        with self._tx() as conn:
            head = conn.execute(
                f"SELECT id, capture_id, {_ts('created')} FROM runs WHERE id = %s", (run_id,)
            ).fetchone()
            if head is None:
                raise KeyError(f"no run {run_id}")
            rows = conn.execute(
                "SELECT rule_id, rule_version, outcome, checked, failed, packets, detail, not_evaluated "
                "FROM verdicts WHERE run_id = %s ORDER BY id",
                (run_id,),
            ).fetchall()
        return {**head, "verdicts": [Verdict.model_validate(r) for r in rows]}

    def runs(self) -> list[dict]:
        """Lists runs as `{id, capture_id, created}`, newest first."""
        with self._tx() as conn:
            return conn.execute(f"SELECT id, capture_id, {_ts('created')} FROM runs ORDER BY id DESC").fetchall()

    def set_explanation(self, run_id: int, rule_id: str, text: str) -> None:
        """Stores or replaces the explanation of one rule's verdict in a run."""
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO explanations (run_id, rule_id, text) VALUES (%s, %s, %s) "
                "ON CONFLICT (run_id, rule_id) DO UPDATE SET text = excluded.text",
                (run_id, rule_id, text),
            )

    def explanation(self, run_id: int, rule_id: str) -> str | None:
        """Returns the stored explanation, or None."""
        with self._tx() as conn:
            row = conn.execute(
                "SELECT text FROM explanations WHERE run_id = %s AND rule_id = %s", (run_id, rule_id)
            ).fetchone()
        return row["text"] if row else None

    # Critiques

    def add_critique(self, rule_id: str, version: int, verdict: str, remarks: list[str]) -> None:
        """Stores a critique of one rule version."""
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO critiques (rule_id, rule_version, verdict, remarks) VALUES (%s, %s, %s, %s)",
                (rule_id, version, verdict, Jsonb(remarks)),
            )

    def critiques(self, rule_id: str, version: int) -> list[dict]:
        """Lists the critiques of one rule version, oldest first."""
        with self._tx() as conn:
            return conn.execute(
                "SELECT verdict, remarks FROM critiques WHERE rule_id = %s AND rule_version = %s ORDER BY id",
                (rule_id, version),
            ).fetchall()


def _page_label(corpus: str, page: str) -> int | str:
    return int(page) if corpus == "dis" else page


def _page_key(corpus: str, page: int | str) -> tuple:
    """Sorts DIS pages by number, and section labels such as `"8200 §4.10"` by each number in turn."""
    if corpus == "dis":
        return (int(page),)
    return tuple(int(part) if i % 2 else part for i, part in enumerate(re.split(r"(\d+)", str(page))))


def _to_chunk(row: dict) -> Chunk:
    return Chunk(
        row["corpus"],
        row["chunk_id"],
        _page_label(row["corpus"], row["page"]),
        row["passage"],
        row["start"],
        row["end_"],
        row["text"],
    )


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _vector_text(vector: list[float]) -> str:
    """Formats a vector as pgvector's text input, such as `[0.5,1.0]`."""
    return "[" + ",".join(str(float(x)) for x in vector) + "]"


def _planted(value: list | None) -> list[PlantedFault] | None:
    return None if value is None else [PlantedFault.model_validate(p) for p in value]


def _fault_kinds(planted: list[PlantedFault] | None) -> list[str]:
    """Returns the distinct planted fault names, in order."""
    return list(dict.fromkeys(p.fault for p in planted or []))


def _labels(value: dict | None) -> Labels | None:
    return None if value is None else Labels.model_validate(value)


def _to_rule(row: dict) -> Rule:
    """Builds a rule from its JSON body, taking `status` from the column that changes."""
    return Rule.model_validate({**row["body"], "status": row["status"]})
