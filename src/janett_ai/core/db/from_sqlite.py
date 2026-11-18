"""Copies a janett-ai SQLite database into an empty Postgres schema, in one transaction, and checks the copy.

The source is read from a snapshot that SQLite's backup API takes, so rows still in the write-ahead log come along
and the read is consistent. Every row passes a preflight before anything is written. Errors name the table, the
row's key, and the column, never a value, because rows can hold licensed text.

The search indexes (the FTS5 tables, `spec_chunks`, the vec0 tables, and their `meta` markers) aren't copied; the
API rebuilds them on startup.
"""

import hashlib
import json
import sqlite3
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from janett_ai.core.db.backfill import backfill_manual_verdicts, backfill_step_components
from janett_ai.core.db.migrate import MigrationError
from janett_ai.core.store import Store

__all__ = ["MigrationError", "migrate_from_sqlite"]

_REQUIRED = object()


@dataclass(frozen=True)
class _Column:
    name: str
    # One of text, int, real, bool, bytes, json, ts.
    kind: str
    nullable: bool = False
    # The value for a source from before this column existed. `_REQUIRED` means every source has it.
    missing: object = _REQUIRED


@dataclass(frozen=True)
class _Parent:
    columns: tuple[str, ...]
    table: str


@dataclass(frozen=True)
class _Table:
    name: str
    key: tuple[str, ...]
    columns: tuple[_Column, ...]
    parents: tuple[_Parent, ...] = ()

    @property
    def identity(self) -> bool:
        """True when `id` is a Postgres identity column whose sequence must move past the copied IDs."""
        return self.key == ("id",) and self.columns[0].kind == "int"


def _c(name: str, kind: str = "text", nullable: bool = False, missing: object = _REQUIRED) -> _Column:
    return _Column(name, kind, nullable, missing)


# Every table the copy carries, parents first. Columns that slices 4 and 5 added carry the default the old
# upgrade helper (`_ADDED_COLUMNS`) gave them.
_TABLES = (
    _Table("requirements", ("id",), (_c("id"), _c("grp", "int"), _c("title"), _c("text"), _c("drafting"))),
    _Table(
        "rules",
        ("id", "version"),
        (_c("id"), _c("version", "int"), _c("status"), _c("author"), _c("body", "json")),
    ),
    _Table("skills", ("name", "version"), (_c("name"), _c("version", "int"), _c("status"), _c("body"))),
    _Table(
        "critiques",
        ("id",),
        (_c("id", "int"), _c("rule_id"), _c("rule_version", "int"), _c("verdict"), _c("remarks", "json")),
        (_Parent(("rule_id", "rule_version"), "rules"),),
    ),
    _Table(
        "captures",
        ("id",),
        (
            _c("id", "int"),
            _c("name"),
            _c("pcap", "bytes"),
            _c("planted", "json", nullable=True),
            _c("created", "ts"),
            _c("protocol", missing="dis"),
            _c("format", missing="pcap"),
            _c("labels", "json", nullable=True, missing=None),
            _c("packets", "int", nullable=True, missing=None),
            _c("fault_kinds", "json", nullable=True, missing=None),
        ),
    ),
    _Table(
        "runs",
        ("id",),
        (_c("id", "int"), _c("capture_id", "int"), _c("created", "ts")),
        (_Parent(("capture_id",), "captures"),),
    ),
    _Table(
        "verdicts",
        ("id",),
        (
            _c("id", "int"),
            _c("run_id", "int"),
            _c("rule_id"),
            _c("rule_version", "int"),
            _c("outcome"),
            _c("checked", "int"),
            _c("failed", "int"),
            _c("packets", "json"),
            _c("detail"),
            _c("not_evaluated", "int", missing=0),
        ),
        (_Parent(("run_id",), "runs"),),
    ),
    _Table(
        "explanations",
        ("run_id", "rule_id"),
        (_c("run_id", "int"), _c("rule_id"), _c("text")),
        (_Parent(("run_id",), "runs"),),
    ),
    _Table(
        "manual_reviews",
        ("id",),
        (_c("id", "int"), _c("capture_id", "int"), _c("seconds", "int"), _c("submitted", "ts")),
        (_Parent(("capture_id",), "captures"),),
    ),
    _Table(
        "manual_flags",
        ("id",),
        (_c("id", "int"), _c("review_id", "int"), _c("requirement"), _c("packets", "json"), _c("note")),
        (_Parent(("review_id",), "manual_reviews"),),
    ),
    _Table(
        "agent_runs",
        ("id",),
        (
            _c("id", "int"),
            _c("capture_id", "int"),
            _c("requirement_id"),
            _c("skill_name"),
            _c("skill_version", "int"),
            _c("model"),
            _c("think", "bool"),
            _c("status"),
            _c("findings", "json", nullable=True),
            _c("summary"),
            _c("error", nullable=True),
            _c("created", "ts"),
            _c("finished", "ts", nullable=True),
            _c("seconds", "real", nullable=True),
            _c("observer_budget", "int", missing=20),
            _c("rounds", "int", missing=1),
            _c("critic_model", nullable=True, missing=None),
        ),
        (_Parent(("capture_id",), "captures"),),
    ),
    _Table(
        "agent_steps",
        ("run_id", "step"),
        (
            _c("run_id", "int"),
            _c("step", "int"),
            _c("kind"),
            _c("content", "json"),
            _c("role", missing="controller"),
            _c("round", "int", missing=1),
        ),
        (_Parent(("run_id",), "agent_runs"),),
    ),
    _Table("meta", ("key",), (_c("key"), _c("value", nullable=True))),
)

# Source tables that hold only search indexes, which the API rebuilds. FTS5 and vec0 tables keep shadow tables
# under their own name as a prefix.
_INDEX_TABLES = ("spec_pages", "chunk_fts", "spec_chunks")
_INDEX_PREFIXES = ("spec_pages_", "chunk_fts_", "chunk_vec_", "sqlite_")

# `meta` keys that mark a built index. Without them, the API indexes both corpora again.
_INDEX_MARKERS = ("spec_sha256", "rfc_sha256")

# Tables every janett-ai database has. A source without them is the wrong file.
_CORE_TABLES = ("requirements", "rules", "captures")

# Stands in for stored text that isn't valid UTF-8.
_NOT_UTF8 = object()


def _is_index_marker(key: str) -> bool:
    return key in _INDEX_MARKERS or key.startswith("vec:")


Row = dict[str, object]


def migrate_from_sqlite(source: Path, store: Store) -> dict[str, tuple[int, int]]:
    """Copies the SQLite database at `source` into `store`'s empty schema and returns `{table: (source, target)}`.

    The copy keeps every ID, runs in one transaction, and commits only after the target matches the source: row
    counts, the set of keys, the SHA-256 of every capture's bytes, and every other column, JSON compared after
    normalizing. The backfills run before the commit, and `store.seed()` adds what the source lacked after it.
    Raises `MigrationError` when the target holds any row, a source row fails the preflight, or the copy differs.
    """
    source = Path(source)
    if not source.is_file():
        raise MigrationError(f"no SQLite database at {source}")
    if not store.is_empty():
        raise MigrationError("the target database isn't empty; migrate into a new database")
    with tempfile.TemporaryDirectory(prefix="janett-migrate-") as tmp:
        snapshot = Path(tmp) / "snapshot.db"
        _snapshot(source, snapshot)
        with closing(sqlite3.connect(snapshot)) as conn:
            data = _read(conn)
    _check_parents(data)
    expected = {t.name: _normalized(t, data[t.name]) for t in _TABLES}
    # One pooled connection and one transaction for the whole copy, so it commits or rolls back as a unit.
    with store._tx() as conn:
        for table in _TABLES:
            columns = [c.name for c in table.columns]
            _insert_rows(conn, table.name, columns, [tuple(row[c] for c in columns) for row in data[table.name]])
        for table in _TABLES:
            if table.identity:
                _move_sequence(conn, table.name)
        counts = {t.name: (len(data[t.name]), _verify(conn, t, expected[t.name])) for t in _TABLES}
        backfill_manual_verdicts(conn)
        backfill_step_components(conn)
    store.seed()
    return counts


def _snapshot(source: Path, target: Path) -> None:
    """Copies `source` to `target` with SQLite's backup API, including rows still in the write-ahead log."""
    try:
        with (
            closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(target)) as dst,
        ):
            src.backup(dst)
    except sqlite3.Error as exc:
        # SQLite's message can quote stored text, so only its error name goes out.
        raise MigrationError(f"can't read {source} as a SQLite database ({_sqlite_error(exc)})") from None


def _sqlite_error(exc: sqlite3.Error) -> str:
    return getattr(exc, "sqlite_errorname", None) or type(exc).__name__


def _read(conn: sqlite3.Connection) -> dict[str, list[Row]]:
    """Reads and checks every row of every copied table. Raises `MigrationError` on the first bad row."""
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    known = {t.name for t in _TABLES}
    for name in sorted(names - known):
        if name not in _INDEX_TABLES and not name.startswith(_INDEX_PREFIXES):
            raise MigrationError(f"source table {name} has no place in the Postgres schema")
    if lacking := [name for name in _CORE_TABLES if name not in names]:
        raise MigrationError(f"the source lacks the {', '.join(lacking)} tables; is it a janett-ai database?")
    return {t.name: list(_read_table(conn, t)) if t.name in names else [] for t in _TABLES}


def _read_table(conn: sqlite3.Connection, table: _Table) -> Iterator[Row]:
    present = [r[1] for r in conn.execute(f'PRAGMA table_info("{table.name}")')]
    wanted = {c.name for c in table.columns}
    for name in present:
        if name not in wanted:
            raise MigrationError(f"source column {table.name}.{name} has no place in the Postgres schema")
    for column in table.columns:
        if column.name not in present and column.missing is _REQUIRED:
            raise MigrationError(f"source table {table.name} lacks the {column.name} column")
    names = [c.name for c in table.columns if c.name in present]
    query = f"SELECT {', '.join(names)} FROM {table.name} ORDER BY {', '.join(table.key)}"
    kinds = {c.name: c.kind for c in table.columns}
    # Text arrives as bytes and is decoded here, because SQLite's own decode error quotes the text.
    conn.text_factory = bytes
    try:
        try:
            rows = conn.execute(query).fetchall()
        except sqlite3.Error as exc:
            raise MigrationError(f"{table.name}: SQLite couldn't read the rows ({_sqlite_error(exc)})") from None
    finally:
        conn.text_factory = str
    for values in rows:
        raw = {n: v if kinds[n] == "bytes" else _decode(v) for n, v in zip(names, values, strict=True)}
        if table.name == "meta" and isinstance(raw["key"], str) and _is_index_marker(raw["key"]):
            continue
        row: Row = {}
        for column in table.columns:
            value = raw.get(column.name, column.missing)
            row[column.name] = _check(table, raw, column, value)
        if table.name == "captures":
            _fill_fault_kinds(row)
        yield row


def _decode(value: object) -> object:
    """Decodes stored text, or returns `_NOT_UTF8` when it isn't valid UTF-8. Other values pass through."""
    if not isinstance(value, bytes):
        return value
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError:
        return _NOT_UTF8


def _where(table: _Table, row: Row) -> str:
    """Names a row by its key, each value shortened, and `?` for a key that isn't valid UTF-8."""
    return f"{table.name} " + ", ".join(f"{k}={_key_value(row.get(k))}" for k in table.key)


def _key_value(value: object) -> str:
    if value is _NOT_UTF8:
        return "?"
    text = repr(value) if isinstance(value, str) else str(value)
    return text if len(text) <= 40 else text[:37] + "..."


def _check(table: _Table, row: Row, column: _Column, value: object) -> object:
    """Returns `value` converted for Postgres. Raises `MigrationError` naming the table, key, and column."""

    def fail(problem: str) -> MigrationError:
        return MigrationError(f"{_where(table, row)} {column.name}: {problem}")

    if value is _NOT_UTF8:
        raise fail("isn't valid UTF-8")
    if value is None:
        if not column.nullable:
            raise fail("is empty, and the column requires a value")
        return None
    match column.kind:
        case "text":
            if not isinstance(value, str):
                raise fail("isn't text")
            if "\x00" in value:
                raise fail("holds a NUL character, which Postgres text can't store")
        case "int":
            if not isinstance(value, int) or isinstance(value, bool):
                raise fail("isn't an integer")
        case "real":
            if not isinstance(value, int | float):
                raise fail("isn't a number")
            value = float(value)
        case "bool":
            if value not in (0, 1) or isinstance(value, float):
                raise fail("isn't 0 or 1")
            value = bool(value)
        case "bytes":
            if not isinstance(value, bytes):
                raise fail("isn't bytes")
        case "json":
            if not isinstance(value, str):
                raise fail("isn't JSON text")
            try:
                parsed = json.loads(value, parse_constant=_reject_constant)
            except ValueError:
                raise fail("isn't valid JSON") from None
            if _has_nul(parsed):
                raise fail("holds a NUL character, which Postgres jsonb can't store")
            value = Jsonb(parsed)
        case "ts":
            if not isinstance(value, str):
                raise fail("isn't a timestamp")
            try:
                parsed = datetime.fromisoformat(value)
            except ValueError:
                raise fail("isn't a timestamp") from None
            # SQLite's CURRENT_TIMESTAMP is UTC and carries no offset.
            value = parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        case _:
            raise AssertionError(column.kind)
    return value


def _has_nul(value: object) -> bool:
    """Returns True when any string or object key inside parsed JSON holds a NUL character."""
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, list):
        return any(_has_nul(v) for v in value)
    if isinstance(value, dict):
        return any("\x00" in k or _has_nul(v) for k, v in value.items())
    return False


def _reject_constant(name: str) -> object:
    raise ValueError(f"{name} isn't valid JSON")


def _fill_fault_kinds(row: Row) -> None:
    """Fills `fault_kinds` from `planted` when it's empty, as the SQLite store's `_fill_fault_kinds` did."""
    planted = row["planted"]
    if row["fault_kinds"] is None and isinstance(planted, Jsonb) and isinstance(planted.obj, list):
        kinds = [p.get("fault") for p in planted.obj if isinstance(p, dict)]
        row["fault_kinds"] = Jsonb(list(dict.fromkeys(k for k in kinds if k is not None)))


def _check_parents(data: dict[str, list[Row]]) -> None:
    """Checks that every foreign key points at a copied row."""
    keys = {t.name: {tuple(r[k] for k in t.key) for r in data[t.name]} for t in _TABLES}
    for table in _TABLES:
        for parent in table.parents:
            for row in data[table.name]:
                if tuple(row[c] for c in parent.columns) not in keys[parent.table]:
                    raise MigrationError(
                        f"{_where(table, row)} {', '.join(parent.columns)}: no {parent.table} row has this key"
                    )


def _insert_rows(conn: psycopg.Connection, table: str, columns: list[str], rows: Iterable[tuple]) -> None:
    """Inserts `rows` into `table`. A database error names the table and constraint only, never a value."""
    query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(table),
        sql.SQL(", ").join(map(sql.Identifier, columns)),
        sql.SQL(", ").join(sql.Placeholder() * len(columns)),
    )
    try:
        conn.cursor().executemany(query, list(rows))
    except psycopg.Error as exc:
        detail = f"constraint {exc.diag.constraint_name}" if exc.diag.constraint_name else type(exc).__name__
        raise MigrationError(f"{table}: Postgres refused a row ({detail})") from None


def _move_sequence(conn: psycopg.Connection, table: str) -> None:
    """Moves the identity sequence of `table` to its largest copied ID, so the next insert gets the ID after it."""
    query = sql.SQL("SELECT setval(pg_get_serial_sequence(%s, 'id'), max(id)) FROM {} HAVING max(id) IS NOT NULL")
    conn.execute(query.format(sql.Identifier(table)), (table,))


def _normalized(table: _Table, rows: list[Row]) -> dict[tuple, tuple]:
    """Returns each row as `{key: values}`, with bytes as a SHA-256 hex digest and JSON as sorted-key text."""
    return {tuple(row[k] for k in table.key): tuple(_norm(c, row[c.name]) for c in table.columns) for row in rows}


def _norm(column: _Column, value: object) -> object:
    if value is None:
        return None
    if column.kind == "bytes":
        return hashlib.sha256(value).hexdigest()  # type: ignore[arg-type]
    if column.kind == "json":
        return json.dumps(value.obj if isinstance(value, Jsonb) else json.loads(value), sort_keys=True)  # type: ignore[arg-type]
    return value


def _verify(conn: psycopg.Connection, table: _Table, expected: dict[tuple, tuple]) -> int:
    """Checks the target rows of `table` against `expected` and returns their count. Raises on any difference."""
    selects = []
    for c in table.columns:
        ident = sql.Identifier(c.name)
        if c.kind == "bytes":
            selects.append(sql.SQL("encode(sha256({}), 'hex') AS {}").format(ident, ident))
        elif c.kind == "json":
            selects.append(sql.SQL("{}::text AS {}").format(ident, ident))
        else:
            selects.append(ident)
    query = sql.SQL("SELECT {} FROM {}").format(sql.SQL(", ").join(selects), sql.Identifier(table.name))
    actual: dict[tuple, tuple] = {}
    for row in conn.execute(query).fetchall():
        values = {c.name: row[c.name] for c in table.columns}
        normalized = tuple(values[c.name] if c.kind == "bytes" else _norm(c, values[c.name]) for c in table.columns)
        actual[tuple(values[k] for k in table.key)] = normalized
    if len(actual) != len(expected):
        raise MigrationError(f"{table.name}: the source has {len(expected)} rows and the target {len(actual)}")
    for key, want in expected.items():
        got = actual.get(key)
        where = f"{table.name} " + ", ".join(f"{k}={v}" for k, v in zip(table.key, key, strict=True))
        if got is None:
            raise MigrationError(f"{where}: the row is missing from the target")
        for column, a, b in zip(table.columns, want, got, strict=True):
            if a != b:
                raise MigrationError(f"{where} {column.name}: the target differs from the source")
    return len(actual)
