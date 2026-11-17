"""SQLite persistence for captures, rules, runs, verdicts, and agent runs.

One connection serves all callers. A lock guards every method, because the
API service calls the store from worker threads.
"""

import json
import logging
import re
import sqlite3
import threading
from pathlib import Path

import sqlite_vec

from janett_ai.core.chunks import Chunk
from janett_ai.core.generate import PlantedFault
from janett_ai.core.ipv6.csv_import import Labels
from janett_ai.core.records import Protocol
from janett_ai.core.requirements import load_requirements
from janett_ai.core.rules.model import Rule, Verdict, load_seed_rules
from janett_ai.core.score import Finding
from janett_ai.core.skills import Skill, load_builtin_skills, parse_skill, render_skill

_RULES_TABLE = """
CREATE TABLE IF NOT EXISTS {name} (
    id TEXT NOT NULL,
    version INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft', 'reviewed', 'approved', 'retired')),
    author TEXT NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (id, version)
);
"""

_SCHEMA = (
    """
CREATE TABLE IF NOT EXISTS requirements (
    id TEXT PRIMARY KEY,
    grp INTEGER NOT NULL,
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    drafting TEXT NOT NULL
);
"""
    + _RULES_TABLE.format(name="rules")
    + """
CREATE TABLE IF NOT EXISTS skills (
    name TEXT NOT NULL,
    version INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft', 'reviewed', 'approved', 'retired')),
    body TEXT NOT NULL,
    PRIMARY KEY (name, version)
);
CREATE TABLE IF NOT EXISTS critiques (
    id INTEGER PRIMARY KEY,
    rule_id TEXT NOT NULL,
    rule_version INTEGER NOT NULL,
    verdict TEXT NOT NULL,
    remarks TEXT NOT NULL,
    FOREIGN KEY (rule_id, rule_version) REFERENCES rules (id, version)
);
CREATE TABLE IF NOT EXISTS captures (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    pcap BLOB NOT NULL,
    planted TEXT,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    protocol TEXT NOT NULL DEFAULT 'dis',
    format TEXT NOT NULL DEFAULT 'pcap',
    labels TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    capture_id INTEGER NOT NULL REFERENCES captures (id),
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS verdicts (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs (id),
    rule_id TEXT NOT NULL,
    rule_version INTEGER NOT NULL,
    outcome TEXT NOT NULL,
    checked INTEGER NOT NULL,
    failed INTEGER NOT NULL,
    packets TEXT NOT NULL,
    detail TEXT NOT NULL,
    not_evaluated INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS explanations (
    run_id INTEGER NOT NULL REFERENCES runs (id),
    rule_id TEXT NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (run_id, rule_id)
);
CREATE TABLE IF NOT EXISTS manual_reviews (
    id INTEGER PRIMARY KEY,
    capture_id INTEGER NOT NULL REFERENCES captures (id),
    seconds INTEGER NOT NULL,
    submitted TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS manual_flags (
    id INTEGER PRIMARY KEY,
    review_id INTEGER NOT NULL REFERENCES manual_reviews (id),
    requirement TEXT NOT NULL,
    packets TEXT NOT NULL,
    note TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_runs (
    id INTEGER PRIMARY KEY,
    capture_id INTEGER NOT NULL REFERENCES captures (id),
    requirement_id TEXT NOT NULL,
    skill_name TEXT NOT NULL,
    skill_version INTEGER NOT NULL,
    model TEXT NOT NULL,
    think INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'done', 'failed', 'stopped')),
    findings TEXT,
    summary TEXT NOT NULL DEFAULT '',
    error TEXT,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished TEXT,
    seconds REAL
);
CREATE TABLE IF NOT EXISTS agent_steps (
    run_id INTEGER NOT NULL REFERENCES agent_runs (id),
    step INTEGER NOT NULL,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    PRIMARY KEY (run_id, step)
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS spec_pages USING fts5(page UNINDEXED, corpus UNINDEXED, text);
CREATE TABLE IF NOT EXISTS spec_chunks (
    corpus TEXT NOT NULL,
    chunk_id TEXT NOT NULL,
    page TEXT NOT NULL,
    passage INTEGER NOT NULL,
    start INTEGER NOT NULL,
    end_ INTEGER NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (corpus, chunk_id)
);
CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(corpus UNINDEXED, chunk_id UNINDEXED, text);
"""
)

_log = logging.getLogger(__name__)
_CORPUS = re.compile(r"[a-z0-9_]+")

# Columns that slices 4 and 5 added; an older database lacks them.
_ADDED_COLUMNS = (
    ("captures", "protocol", "TEXT NOT NULL DEFAULT 'dis'"),
    ("captures", "format", "TEXT NOT NULL DEFAULT 'pcap'"),
    ("captures", "labels", "TEXT"),
    ("verdicts", "not_evaluated", "INTEGER NOT NULL DEFAULT 0"),
    # The listing reads these instead of parsing each capture. NULL packets means not counted yet.
    ("captures", "packets", "INTEGER"),
    ("captures", "fault_kinds", "TEXT"),
    # Slice 5: agent run settings, and each step's role and controller round.
    ("agent_runs", "observer_budget", "INTEGER NOT NULL DEFAULT 20"),
    ("agent_runs", "rounds", "INTEGER NOT NULL DEFAULT 1"),
    ("agent_runs", "critic_model", "TEXT"),
    ("agent_steps", "role", "TEXT NOT NULL DEFAULT 'controller'"),
    ("agent_steps", "round", "INTEGER NOT NULL DEFAULT 1"),
)

# Each status's only allowed next status. `retired` is terminal.
_NEXT_STATUS = {"draft": "reviewed", "reviewed": "approved", "approved": "retired"}
_FROZEN = ("approved", "retired")


class Conflict(Exception):
    """Raised when a rule change breaks the draft, reviewed, approved, retired lifecycle."""


class Store:
    """Persists everything the workbench keeps. Safe to share between threads."""

    def __init__(self, path: str | Path) -> None:
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self.vectors_available = self._load_vectors()
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.executescript(_SCHEMA)
            self._allow_retired()
            self._add_columns()
            self._fill_fault_kinds()
            self._add_spec_corpus()
            self._seed()
            self._seed_skills()

    def _load_vectors(self) -> bool:
        """Loads the sqlite-vec extension. Returns False, and logs a warning, when the build can't."""
        try:
            self._conn.enable_load_extension(True)
            sqlite_vec.load(self._conn)
            self._conn.enable_load_extension(False)
        except (AttributeError, sqlite3.Error, OSError) as exc:
            _log.warning("sqlite-vec is unavailable; search uses keywords only: %s", exc)
            return False
        return True

    def close(self) -> None:
        """Closes the connection."""
        with self._lock:
            self._conn.close()

    def _allow_retired(self) -> None:
        """Rebuilds a `rules` table from before the `retired` status, whose CHECK rejects it."""
        sql = self._conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'rules'").fetchone()[0]
        if "'retired'" in sql:
            return
        # SQLite can't alter a CHECK constraint, so copy the rows into a new table.
        self._conn.execute("PRAGMA foreign_keys = OFF")
        try:
            with self._conn:
                self._conn.execute(_RULES_TABLE.format(name="rules_new"))
                self._conn.execute("INSERT INTO rules_new SELECT id, version, status, author, body FROM rules")
                self._conn.execute("DROP TABLE rules")
                self._conn.execute("ALTER TABLE rules_new RENAME TO rules")
        finally:
            self._conn.execute("PRAGMA foreign_keys = ON")

    def _add_columns(self) -> None:
        """Adds each column from `_ADDED_COLUMNS` that an older database lacks."""
        for table, column, ddl in _ADDED_COLUMNS:
            if column not in {row["name"] for row in self._conn.execute(f"PRAGMA table_info({table})")}:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

    def _fill_fault_kinds(self) -> None:
        """Fills `fault_kinds` for planted captures stored before the column existed."""
        rows = self._conn.execute(
            "SELECT id, planted FROM captures WHERE fault_kinds IS NULL AND planted IS NOT NULL"
        ).fetchall()
        with self._conn:
            for row in rows:
                self._conn.execute(
                    "UPDATE captures SET fault_kinds = ? WHERE id = ?",
                    (json.dumps(_fault_kinds(_planted(row["planted"]))), row["id"]),
                )

    def _add_spec_corpus(self) -> None:
        """Recreates a `spec_pages` table from before the `corpus` column.

        An FTS5 table can't gain a column. Clearing both corpora's hashes makes the DIS PDF and the RFCs index again.
        """
        if "corpus" in {row["name"] for row in self._conn.execute("PRAGMA table_info(spec_pages)")}:
            return
        with self._conn:
            self._conn.execute("DROP TABLE spec_pages")
            self._conn.execute("CREATE VIRTUAL TABLE spec_pages USING fts5(page UNINDEXED, corpus UNINDEXED, text)")
            self._conn.execute("DELETE FROM meta WHERE key IN ('spec_sha256', 'rfc_sha256')")

    def _seed(self) -> None:
        """Adds each seed requirement and seed rule ID that has no row yet.

        A rule ID that has any row, even a retired or edited one, is left alone.
        A database from slice 3 therefore gains the IPv6 seeds and keeps its DIS rules as they are.
        The one exception: a stored seed rule with the shipped version and no citations gains the shipped
        citations, so a database from before slice 5 cites its sources. Its status and other fields stay.
        """
        with self._conn:
            for r in load_requirements():
                self._conn.execute(
                    "INSERT OR IGNORE INTO requirements (id, grp, title, text, drafting) VALUES (?, ?, ?, ?, ?)",
                    (r.id, r.group, r.title, r.text, r.drafting),
                )
            for rule in load_seed_rules():
                if self._conn.execute("SELECT 1 FROM rules WHERE id = ?", (rule.id,)).fetchone() is None:
                    self._insert_rule(rule.model_copy(update={"status": "approved"}))
                    continue
                row = self._conn.execute(
                    "SELECT body FROM rules WHERE id = ? AND version = ? AND author = 'seed'", (rule.id, rule.version)
                ).fetchone()
                body = json.loads(row["body"]) if row else None
                if body is not None and not body.get("citations") and rule.citations:
                    body["citations"] = [c.model_dump(mode="json") for c in rule.citations]
                    self._conn.execute(
                        "UPDATE rules SET body = ? WHERE id = ? AND version = ?",
                        (json.dumps(body), rule.id, rule.version),
                    )

    def _seed_skills(self) -> None:
        """Adds each built-in skill that has no row yet as approved version 1, and refreshes the rest.

        Version 1 is always the built-in text, and user edits are later versions. A stored version 1 whose body
        differs from the shipped text gains the shipped text and keeps its status, so an upgraded database runs
        the current instructions.
        """
        with self._conn:
            for skill in load_builtin_skills():
                body = render_skill(skill)
                row = self._conn.execute(
                    "SELECT body FROM skills WHERE name = ? AND version = 1", (skill.name,)
                ).fetchone()
                if row is not None:
                    if row["body"] != body:
                        self._conn.execute(
                            "UPDATE skills SET body = ? WHERE name = ? AND version = 1", (body, skill.name)
                        )
                elif self._conn.execute("SELECT 1 FROM skills WHERE name = ?", (skill.name,)).fetchone() is None:
                    self._conn.execute(
                        "INSERT INTO skills (name, version, status, body) VALUES (?, 1, 'approved', ?)",
                        (skill.name, body),
                    )

    def _insert_rule(self, rule: Rule) -> None:
        self._conn.execute(
            "INSERT INTO rules (id, version, status, author, body) VALUES (?, ?, ?, ?, ?)",
            (rule.id, rule.version, rule.status, rule.author, json.dumps(rule.model_dump(mode="json"))),
        )

    def _next_version(self, rule_id: str) -> int:
        row = self._conn.execute("SELECT max(version) FROM rules WHERE id = ?", (rule_id,)).fetchone()
        return (row[0] or 0) + 1

    def _rule(self, rule_id: str, version: int) -> Rule:
        row = self._conn.execute(
            "SELECT body, status FROM rules WHERE id = ? AND version = ?", (rule_id, version)
        ).fetchone()
        if row is None:
            raise KeyError(f"no rule {rule_id} version {version}")
        return _to_rule(row)

    # Meta

    def get_meta(self, key: str) -> str | None:
        """Returns the stored value for `key`, or None."""
        with self._lock:
            row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        """Stores `value` under `key`, replacing any earlier value."""
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    # Spec pages

    def replace_spec_pages(self, pages: list[tuple[int | str, str]], corpus: str = "dis") -> None:
        """Replaces the indexed pages of one `corpus` with `pages`, given as (page label, text).

        A DIS page label is a 1-based page number. An IPv6 label is a section such as `"8200 §3"`.
        """
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM spec_pages WHERE corpus = ?", (corpus,))
            self._conn.executemany(
                "INSERT INTO spec_pages (page, corpus, text) VALUES (?, ?, ?)",
                [(str(page), corpus, text) for page, text in pages],
            )

    def search_spec(self, match: str, k: int, corpus: str = "dis") -> list[tuple[int | str, str]]:
        """Returns up to `k` (page label, text) rows of `corpus` for an FTS5 `match` expression, best `bm25` first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT page, text FROM spec_pages WHERE spec_pages MATCH ? AND corpus = ? "
                "ORDER BY bm25(spec_pages) LIMIT ?",
                (match, corpus, k),
            ).fetchall()
        return [(int(r["page"]) if corpus == "dis" else r["page"], r["text"]) for r in rows]

    def spec_page_count(self, corpus: str = "dis") -> int:
        """Returns the number of indexed pages in `corpus`."""
        with self._lock:
            row = self._conn.execute("SELECT count(*) FROM spec_pages WHERE corpus = ?", (corpus,)).fetchone()
        return int(row[0])

    def spec_pages(self, corpus: str) -> list[int | str]:
        """Returns the page labels of `corpus` in indexed order."""
        with self._lock:
            rows = self._conn.execute("SELECT page FROM spec_pages WHERE corpus = ? ORDER BY rowid", (corpus,))
            return [_page_label(corpus, r["page"]) for r in rows.fetchall()]

    def spec_page(self, corpus: str, page: int | str) -> str | None:
        """Returns the full text of one page or section, or None when it isn't indexed."""
        with self._lock:
            row = self._conn.execute(
                "SELECT text FROM spec_pages WHERE corpus = ? AND page = ?", (corpus, str(page))
            ).fetchone()
        return None if row is None else row["text"]

    # Spec passages

    def replace_chunks(self, corpus: str, chunks: list[Chunk]) -> None:
        """Replaces the stored passages of one `corpus` with `chunks`."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM spec_chunks WHERE corpus = ?", (corpus,))
            self._conn.execute("DELETE FROM chunk_fts WHERE corpus = ?", (corpus,))
            self._drop_vectors(corpus)  # vector rows key on chunk rowids, which this rewrite reassigns
            self._conn.executemany(
                "INSERT INTO spec_chunks (corpus, chunk_id, page, passage, start, end_, text) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(c.corpus, c.chunk_id, str(c.page), c.passage, c.start, c.end, c.text) for c in chunks],
            )
            self._conn.executemany(
                "INSERT INTO chunk_fts (corpus, chunk_id, text) VALUES (?, ?, ?)",
                [(c.corpus, c.chunk_id, c.text) for c in chunks],
            )

    def corpus_chunks(self, corpus: str) -> list[Chunk]:
        """Returns every passage of `corpus` in insertion order."""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM spec_chunks WHERE corpus = ? ORDER BY rowid", (corpus,)).fetchall()
        return [_to_chunk(r) for r in rows]

    # Passage vectors

    def _vec_table(self, corpus: str) -> str:
        if not _CORPUS.fullmatch(corpus):
            raise ValueError(f"invalid corpus name: {corpus!r}")
        return f"chunk_vec_{corpus}"

    def _drop_vectors(self, corpus: str) -> None:
        """Drops the vector table of `corpus` and clears its meta marker. The caller holds the lock."""
        if self.vectors_available:
            self._conn.execute(f"DROP TABLE IF EXISTS {self._vec_table(corpus)}")
        self._conn.execute("DELETE FROM meta WHERE key = ?", (f"vec:{corpus}",))

    def replace_vectors(self, corpus: str, dim: int, rows: list[tuple[str, list[float]]]) -> None:
        """Replaces the vectors of `corpus` with `rows` of (chunk ID, vector), recreating the table at `dim`."""
        table = self._vec_table(corpus)
        with self._lock, self._conn:
            self._conn.execute(f"DROP TABLE IF EXISTS {table}")
            self._conn.execute(f"CREATE VIRTUAL TABLE {table} USING vec0(embedding float[{int(dim)}])")
            for chunk_id, vector in rows:
                found = self._conn.execute(
                    "SELECT rowid FROM spec_chunks WHERE corpus = ? AND chunk_id = ?", (corpus, chunk_id)
                ).fetchone()
                if found is not None:
                    self._conn.execute(
                        f"INSERT INTO {table} (rowid, embedding) VALUES (?, ?)",
                        (found[0], sqlite_vec.serialize_float32(vector)),
                    )

    def vector_count(self, corpus: str) -> int:
        """Returns how many vectors `corpus` has, or 0 when it has none or vectors are unavailable."""
        table = self._vec_table(corpus)
        with self._lock:
            if not self.vectors_available or not self._has_table(table):
                return 0
            return self._conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    def nearest_chunks(self, corpus: str, vector: list[float], k: int) -> list[Chunk]:
        """Returns the `k` passages of `corpus` nearest to `vector`, closest first."""
        table = self._vec_table(corpus)
        with self._lock:
            if not self.vectors_available or not self._has_table(table):
                return []
            rows = self._conn.execute(
                f"SELECT c.* FROM (SELECT rowid, distance FROM {table} WHERE embedding MATCH ? AND k = ?) v "
                "JOIN spec_chunks c ON c.rowid = v.rowid ORDER BY v.distance",
                (sqlite_vec.serialize_float32(vector), k),
            ).fetchall()
        return [_to_chunk(r) for r in rows]

    def _has_table(self, name: str) -> bool:
        return self._conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone() is not None

    def chunk(self, corpus: str, chunk_id: str) -> Chunk | None:
        """Returns one passage, or None when `chunk_id` isn't stored."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM spec_chunks WHERE corpus = ? AND chunk_id = ?", (corpus, chunk_id)
            ).fetchone()
        return None if row is None else _to_chunk(row)

    def chunks_on_page(self, corpus: str, page: int | str) -> list[Chunk]:
        """Returns the passages of one page or section in order."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM spec_chunks WHERE corpus = ? AND page = ? ORDER BY passage", (corpus, str(page))
            ).fetchall()
        return [_to_chunk(r) for r in rows]

    def search_chunks_fts(self, match: str, k: int, corpus: str) -> list[Chunk]:
        """Returns up to `k` passages of `corpus` for an FTS5 `match` expression, best `bm25` first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT c.* FROM chunk_fts f JOIN spec_chunks c ON c.corpus = f.corpus AND c.chunk_id = f.chunk_id "
                "WHERE chunk_fts MATCH ? AND f.corpus = ? ORDER BY bm25(chunk_fts) LIMIT ?",
                (match, corpus, k),
            ).fetchall()
        return [_to_chunk(r) for r in rows]

    def chunk_count(self, corpus: str) -> int:
        """Returns the number of stored passages in `corpus`."""
        with self._lock:
            row = self._conn.execute("SELECT count(*) FROM spec_chunks WHERE corpus = ?", (corpus,)).fetchone()
        return int(row[0])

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
        planted_json = None if planted is None else json.dumps([p.model_dump(mode="json") for p in planted])
        labels_json = None if labels is None else labels.model_dump_json()
        kinds_json = None if planted is None else json.dumps(_fault_kinds(planted))
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO captures (name, pcap, planted, protocol, format, labels, packets, fault_kinds) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (name, pcap, planted_json, protocol, format, labels_json, packets, kinds_json),
            )
        return int(cur.lastrowid)  # type: ignore[arg-type]

    def capture(self, capture_id: int) -> tuple[str, bytes, list[PlantedFault] | None]:
        """Returns the name, pcap bytes, and planted faults of a capture."""
        with self._lock:
            row = self._conn.execute("SELECT name, pcap, planted FROM captures WHERE id = ?", (capture_id,)).fetchone()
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
        with self._lock:
            row = self._conn.execute(f"SELECT {columns} FROM captures WHERE id = ?", (capture_id,)).fetchone()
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
        with self._lock:
            row = self._conn.execute("SELECT planted FROM captures WHERE id = ?", (capture_id,)).fetchone()
        if row is None:
            raise KeyError(f"no capture {capture_id}")
        return _planted(row["planted"])

    def uncounted_captures(self) -> list[int]:
        """Returns the IDs of captures whose packet count isn't stored yet, such as those from slice 3."""
        with self._lock:
            return [r["id"] for r in self._conn.execute("SELECT id FROM captures WHERE packets IS NULL ORDER BY id")]

    def set_capture_packets(self, capture_id: int, packets: int) -> None:
        """Stores a capture's packet count."""
        with self._lock, self._conn:
            self._conn.execute("UPDATE captures SET packets = ? WHERE id = ?", (packets, capture_id))

    def captures(self) -> list[dict]:
        """Lists captures without their bytes, oldest first, and never parses them.

        Each item has `id`, `name`, `created`, `size`, `protocol`, `format`, `packets`, `has_planted`,
        `labeled`, and `fault_kinds`, the distinct planted fault names in order.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, name, created, length(pcap) AS size, planted IS NOT NULL AS has_planted, protocol, "
                "format, labels IS NOT NULL AS labeled, packets, fault_kinds FROM captures ORDER BY id"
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
                "has_planted": bool(r["has_planted"]),
                "labeled": bool(r["labeled"]),
                "fault_kinds": json.loads(r["fault_kinds"]) if r["fault_kinds"] else [],
            }
            for r in rows
        ]

    # Manual reviews

    def add_manual_review(self, capture_id: int, seconds: int, flags: list[Finding]) -> int:
        """Stores a manual review of a capture with its flags and returns its ID."""
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO manual_reviews (capture_id, seconds) VALUES (?, ?)", (capture_id, seconds)
            )
            review_id = int(cur.lastrowid)  # type: ignore[arg-type]
            self._conn.executemany(
                "INSERT INTO manual_flags (review_id, requirement, packets, note) VALUES (?, ?, ?, ?)",
                [(review_id, f.requirement, json.dumps(f.packets), f.note) for f in flags],
            )
        return review_id

    def manual_review(self, review_id: int) -> dict:
        """Returns a manual review as `{id, capture_id, seconds, submitted, flags}`."""
        with self._lock:
            head = self._conn.execute(
                "SELECT id, capture_id, seconds, submitted FROM manual_reviews WHERE id = ?", (review_id,)
            ).fetchone()
            if head is None:
                raise KeyError(f"no manual review {review_id}")
            rows = self._conn.execute(
                "SELECT requirement, packets, note FROM manual_flags WHERE review_id = ? ORDER BY id", (review_id,)
            ).fetchall()
        flags = [Finding(requirement=r["requirement"], packets=json.loads(r["packets"]), note=r["note"]) for r in rows]
        return {**dict(head), "flags": flags}

    def manual_reviews(self, capture_id: int | None = None) -> list[dict]:
        """Lists manual reviews with `flag_count` and no flags, newest first, optionally for one capture."""
        sql = (
            "SELECT m.id, m.capture_id, m.seconds, m.submitted, "
            "(SELECT count(*) FROM manual_flags f WHERE f.review_id = m.id) AS flag_count FROM manual_reviews m"
        )
        args: tuple = ()
        if capture_id is not None:
            sql += " WHERE m.capture_id = ?"
            args = (capture_id,)
        with self._lock:
            rows = self._conn.execute(sql + " ORDER BY m.id DESC", args).fetchall()
        return [dict(r) for r in rows]

    # Rules

    def add_rule(self, rule: Rule) -> Rule:
        """Stores `rule` as a draft with the next version for its ID."""
        with self._lock, self._conn:
            new = rule.model_copy(update={"status": "draft", "version": self._next_version(rule.id)})
            self._insert_rule(new)
        return new

    def set_status(self, rule_id: str, version: int, status: str) -> Rule:
        """Moves a rule one step along draft, reviewed, approved, retired. Raises `Conflict` otherwise."""
        with self._lock, self._conn:
            rule = self._rule(rule_id, version)
            if _NEXT_STATUS.get(rule.status) != status:
                raise Conflict(f"cannot move {rule_id} v{version} from {rule.status} to {status}")
            self._conn.execute("UPDATE rules SET status = ? WHERE id = ? AND version = ?", (status, rule_id, version))
            return rule.model_copy(update={"status": status})

    def edit_rule(self, rule_id: str, version: int, rule: Rule) -> Rule:
        """Replaces a draft or reviewed rule's content, or adds a new draft version of an approved or retired one."""
        with self._lock, self._conn:
            current = self._rule(rule_id, version)
            if current.status in _FROZEN:
                new = rule.model_copy(update={"id": rule_id, "status": "draft", "version": self._next_version(rule_id)})
                self._insert_rule(new)
                return new
            new = rule.model_copy(update={"id": rule_id, "status": "draft", "version": version})
            self._conn.execute(
                "UPDATE rules SET status = ?, author = ?, body = ? WHERE id = ? AND version = ?",
                (new.status, new.author, json.dumps(new.model_dump(mode="json")), rule_id, version),
            )
            return new

    def rules(self, status: str | None = None) -> list[Rule]:
        """Lists every rule version, optionally only those with `status`."""
        sql = "SELECT body, status FROM rules"
        args: tuple = ()
        if status is not None:
            sql += " WHERE status = ?"
            args = (status,)
        with self._lock:
            rows = self._conn.execute(sql + " ORDER BY id, version", args).fetchall()
        return [_to_rule(r) for r in rows]

    def approved_rules(self, protocol: Protocol) -> list[Rule]:
        """Returns the latest approved version of each `protocol` rule ID that isn't retired.

        A rule ID whose latest approved or retired version is retired is left out,
        so retiring it never brings back an older approved version.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT body, status FROM rules r WHERE status = 'approved' "
                "AND version = (SELECT max(version) FROM rules WHERE id = r.id AND status IN ('approved', 'retired')) "
                "ORDER BY id"
            ).fetchall()
        return [rule for rule in map(_to_rule, rows) if rule.protocol == protocol]

    # Skills

    def add_skill(self, skill: Skill) -> int:
        """Stores `skill` as a draft with the next version for its name and returns the version."""
        with self._lock, self._conn:
            row = self._conn.execute("SELECT max(version) FROM skills WHERE name = ?", (skill.name,)).fetchone()
            version = (row[0] or 0) + 1
            self._conn.execute(
                "INSERT INTO skills (name, version, status, body) VALUES (?, ?, 'draft', ?)",
                (skill.name, version, render_skill(skill)),
            )
        return version

    def skill(self, name: str, version: int) -> dict:
        """Returns a skill version as `{name, version, status, text, skill}`."""
        with self._lock:
            row = self._conn.execute(
                "SELECT status, body FROM skills WHERE name = ? AND version = ?", (name, version)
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
        with self._lock:
            rows = self._conn.execute(
                "SELECT name, version, status, body FROM skills ORDER BY name, version"
            ).fetchall()
        return [
            {"name": r["name"], "version": r["version"], "status": r["status"], "skill": parse_skill(r["body"])}
            for r in rows
        ]

    def set_skill_status(self, name: str, version: int, status: str) -> dict:
        """Moves a skill one step along draft, reviewed, approved, retired. Raises `Conflict` otherwise."""
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT status, body FROM skills WHERE name = ? AND version = ?", (name, version)
            ).fetchone()
            if row is None:
                raise KeyError(f"no skill {name} version {version}")
            if _NEXT_STATUS.get(row["status"]) != status:
                raise Conflict(f"cannot move skill {name} v{version} from {row['status']} to {status}")
            self._conn.execute("UPDATE skills SET status = ? WHERE name = ? AND version = ?", (status, name, version))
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
        with self._lock:
            rows = self._conn.execute(
                "SELECT version, body FROM skills s WHERE status = 'approved' "
                "AND version = (SELECT max(version) FROM skills WHERE name = s.name AND status IN ('approved', 'retired')) "
                "ORDER BY name"
            ).fetchall()
        for row in rows:
            skill = parse_skill(row["body"])
            if requirement_id in skill.covers:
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
        observer_budget: int = 20,
        rounds: int = 1,
        critic_model: str | None = None,
    ) -> int:
        """Stores a new agent run with status `running` and returns its ID."""
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO agent_runs (capture_id, requirement_id, skill_name, skill_version, model, think, status, "
                "observer_budget, rounds, critic_model) VALUES (?, ?, ?, ?, ?, ?, 'running', ?, ?, ?)",
                (
                    capture_id,
                    requirement_id,
                    skill_name,
                    skill_version,
                    model,
                    int(think),
                    observer_budget,
                    rounds,
                    critic_model,
                ),
            )
        return int(cur.lastrowid)  # type: ignore[arg-type]

    def add_agent_step(self, run_id: int, kind: str, content: dict, role: str = "controller", round: int = 1) -> int:
        """Appends one step to an agent run's trace and returns its number, starting at 1.

        `role` is the agent role that took the step, and `round` is the controller round it belongs to.
        """
        with self._lock, self._conn:
            row = self._conn.execute("SELECT max(step) FROM agent_steps WHERE run_id = ?", (run_id,)).fetchone()
            step = (row[0] or 0) + 1
            self._conn.execute(
                'INSERT INTO agent_steps (run_id, step, kind, content, role, "round") VALUES (?, ?, ?, ?, ?, ?)',
                (run_id, step, kind, json.dumps(content), role, round),
            )
        return step

    def finish_agent_run(
        self, run_id: int, status: str, findings: list[Finding], summary: str, error: str | None, seconds: float
    ) -> None:
        """Records how an agent run ended."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE agent_runs SET status = ?, findings = ?, summary = ?, error = ?, seconds = ?, "
                "finished = CURRENT_TIMESTAMP WHERE id = ?",
                (status, json.dumps([f.model_dump() for f in findings]), summary, error, seconds, run_id),
            )

    def agent_run(self, run_id: int) -> dict:
        """Returns an agent run with its `steps`; `findings` is a list of finding dicts, or None while running."""
        with self._lock:
            head = self._conn.execute("SELECT * FROM agent_runs WHERE id = ?", (run_id,)).fetchone()
            if head is None:
                raise KeyError(f"no agent run {run_id}")
            rows = self._conn.execute(
                'SELECT step, kind, content, role, "round" FROM agent_steps WHERE run_id = ? ORDER BY step', (run_id,)
            ).fetchall()
        steps = [
            {
                "step": r["step"],
                "kind": r["kind"],
                "content": json.loads(r["content"]),
                "role": r["role"],
                "round": r["round"],
            }
            for r in rows
        ]
        return {**_agent_run_row(head), "steps": steps}

    def agent_runs(self, capture_id: int | None = None, limit: int | None = None) -> list[dict]:
        """Lists agent runs without their steps, newest first, optionally for one capture and at most `limit`."""
        sql = "SELECT * FROM agent_runs"
        args: tuple = ()
        if capture_id is not None:
            sql += " WHERE capture_id = ?"
            args = (capture_id,)
        sql += " ORDER BY id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            args += (limit,)
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [_agent_run_row(r) for r in rows]

    def running_agent_run(self) -> int | None:
        """Returns the ID of the agent run that is running, or None."""
        with self._lock:
            row = self._conn.execute("SELECT id FROM agent_runs WHERE status = 'running' LIMIT 1").fetchone()
        return row[0] if row else None

    def fail_running_agent_runs(self, reason: str) -> int:
        """Marks every running agent run as failed with `reason` and returns how many changed."""
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE agent_runs SET status = 'failed', error = ?, finished = CURRENT_TIMESTAMP "
                "WHERE status = 'running'",
                (reason,),
            )
        return cur.rowcount

    # Runs

    def add_run(self, capture_id: int, verdicts: list[Verdict]) -> int:
        """Stores a run of rules over a capture and returns its ID."""
        with self._lock, self._conn:
            cur = self._conn.execute("INSERT INTO runs (capture_id) VALUES (?)", (capture_id,))
            run_id = int(cur.lastrowid)  # type: ignore[arg-type]
            self._conn.executemany(
                "INSERT INTO verdicts "
                "(run_id, rule_id, rule_version, outcome, checked, failed, packets, detail, not_evaluated) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        run_id,
                        v.rule_id,
                        v.rule_version,
                        v.outcome,
                        v.checked,
                        v.failed,
                        json.dumps(v.packets),
                        v.detail,
                        v.not_evaluated,
                    )
                    for v in verdicts
                ],
            )
        return run_id

    def run(self, run_id: int) -> dict:
        """Returns a run as `{id, capture_id, created, verdicts}`."""
        with self._lock:
            head = self._conn.execute("SELECT id, capture_id, created FROM runs WHERE id = ?", (run_id,)).fetchone()
            if head is None:
                raise KeyError(f"no run {run_id}")
            rows = self._conn.execute(
                "SELECT rule_id, rule_version, outcome, checked, failed, packets, detail, not_evaluated "
                "FROM verdicts WHERE run_id = ? ORDER BY id",
                (run_id,),
            ).fetchall()
        verdicts = [Verdict.model_validate({**dict(r), "packets": json.loads(r["packets"])}) for r in rows]
        return {**dict(head), "verdicts": verdicts}

    def runs(self) -> list[dict]:
        """Lists runs as `{id, capture_id, created}`, newest first."""
        with self._lock:
            rows = self._conn.execute("SELECT id, capture_id, created FROM runs ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]

    def set_explanation(self, run_id: int, rule_id: str, text: str) -> None:
        """Stores or replaces the explanation of one rule's verdict in a run."""
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO explanations (run_id, rule_id, text) VALUES (?, ?, ?) "
                "ON CONFLICT (run_id, rule_id) DO UPDATE SET text = excluded.text",
                (run_id, rule_id, text),
            )

    def explanation(self, run_id: int, rule_id: str) -> str | None:
        """Returns the stored explanation, or None."""
        with self._lock:
            row = self._conn.execute(
                "SELECT text FROM explanations WHERE run_id = ? AND rule_id = ?", (run_id, rule_id)
            ).fetchone()
        return row[0] if row else None

    # Critiques

    def add_critique(self, rule_id: str, version: int, verdict: str, remarks: list[str]) -> None:
        """Stores a critique of one rule version."""
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO critiques (rule_id, rule_version, verdict, remarks) VALUES (?, ?, ?, ?)",
                (rule_id, version, verdict, json.dumps(remarks)),
            )

    def critiques(self, rule_id: str, version: int) -> list[dict]:
        """Lists the critiques of one rule version, oldest first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT verdict, remarks FROM critiques WHERE rule_id = ? AND rule_version = ? ORDER BY id",
                (rule_id, version),
            ).fetchall()
        return [{"verdict": r["verdict"], "remarks": json.loads(r["remarks"])} for r in rows]


def _page_label(corpus: str, page: str) -> int | str:
    return int(page) if corpus == "dis" else page


def _to_chunk(row: sqlite3.Row) -> Chunk:
    return Chunk(
        row["corpus"],
        row["chunk_id"],
        _page_label(row["corpus"], row["page"]),
        row["passage"],
        row["start"],
        row["end_"],
        row["text"],
    )


def _planted(text: str | None) -> list[PlantedFault] | None:
    return None if text is None else [PlantedFault.model_validate(p) for p in json.loads(text)]


def _fault_kinds(planted: list[PlantedFault] | None) -> list[str]:
    """Returns the distinct planted fault names, in order."""
    return list(dict.fromkeys(p.fault for p in planted or []))


def _labels(text: str | None) -> Labels | None:
    return None if text is None else Labels.model_validate_json(text)


def _to_rule(row: sqlite3.Row) -> Rule:
    """Builds a rule from its JSON body, taking `status` from the column that changes."""
    return Rule.model_validate({**json.loads(row["body"]), "status": row["status"]})


def _agent_run_row(row: sqlite3.Row) -> dict:
    """Builds an agent run dict, decoding `think` and the `findings` JSON."""
    findings = None if row["findings"] is None else json.loads(row["findings"])
    return {**dict(row), "think": bool(row["think"]), "findings": findings}
