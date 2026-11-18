"""Applies the numbered SQL migrations in `migrations/`, each once, under an advisory lock."""

import hashlib
from pathlib import Path

import psycopg

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


class MigrationError(Exception):
    """Raised when an applied migration file has changed since it ran, or a SQLite import fails its checks."""


def apply_migrations(conninfo: str, *, search_path: str | None = None, lock_timeout_s: int = 60) -> list[str]:
    """Applies each unapplied `NNNN_*.sql` file in name order and returns the names it applied.

    Uses its own connection, not a pool. An advisory lock keyed on the current schema serializes concurrent
    callers, so each file runs once. Each file runs in its own transaction. A changed checksum on an applied
    file raises `MigrationError`.
    """
    options = f"-c search_path={search_path}" if search_path else None
    applied: list[str] = []
    with psycopg.connect(conninfo, autocommit=True, options=options) as conn:
        conn.execute(f"set lock_timeout = '{int(lock_timeout_s)}s'")
        conn.execute("select pg_advisory_lock(hashtext('janett:migrate:' || current_schema()))")
        try:
            conn.execute(
                "create table if not exists schema_migrations ("
                "name text primary key, sha256 text not null, applied timestamptz not null default now())"
            )
            done = dict(conn.execute("select name, sha256 from schema_migrations").fetchall())
            for path in sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql")):
                text = path.read_text(encoding="utf-8")
                digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
                if path.name in done:
                    if done[path.name] != digest:
                        raise MigrationError(f"{path.name} changed after it was applied")
                    continue
                with conn.transaction():
                    conn.execute(text)
                    conn.execute("insert into schema_migrations (name, sha256) values (%s, %s)", (path.name, digest))
                applied.append(path.name)
        finally:
            conn.execute("select pg_advisory_unlock(hashtext('janett:migrate:' || current_schema()))")
    return applied
