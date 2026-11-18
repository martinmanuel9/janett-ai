"""The `janett` command line."""

import argparse
import os
import sqlite3
import sys
from pathlib import Path

import psycopg

from janett_ai.core.db import DatabaseConfigError, conninfo_from_env
from janett_ai.core.db.from_sqlite import MigrationError, migrate_from_sqlite
from janett_ai.core.store import Store


def main(argv: list[str] | None = None) -> int:
    """Runs one `janett` subcommand and returns its exit status."""
    parser = argparse.ArgumentParser(prog="janett", description="Janett AI administration commands.")
    commands = parser.add_subparsers(dest="command", required=True)
    migrate = commands.add_parser(
        "migrate-sqlite",
        help="Copy a janett-ai SQLite database into the empty Postgres database that JANETT_DB_* names.",
        description="Copy a janett-ai SQLite database into the empty Postgres database that JANETT_DB_* names. "
        "Stop the API first.",
    )
    migrate.add_argument(
        "--from",
        dest="source",
        type=Path,
        default=Path(os.environ.get("JANETT_SQLITE_PATH", "/data/janett.db")),
        help="Path to the SQLite database. Defaults to JANETT_SQLITE_PATH, or /data/janett.db.",
    )
    args = parser.parse_args(argv)
    return _migrate_sqlite(args.source)


def _migrate_sqlite(source: Path) -> int:
    try:
        store = Store(conninfo_from_env(), seed=False)
    except (DatabaseConfigError, psycopg.Error) as exc:
        print(f"janett: can't open the Postgres database: {_describe(exc)}", file=sys.stderr)
        return 1
    try:
        counts = migrate_from_sqlite(source, store)
    except (MigrationError, psycopg.Error, sqlite3.Error, OSError) as exc:
        print(f"janett: the migration failed: {_describe(exc)}", file=sys.stderr)
        return 1
    finally:
        store.close()
    for table, (source_rows, target_rows) in counts.items():
        print(f"{table}: {source_rows} → {target_rows}")
    return 0


def _describe(exc: Exception) -> str:
    """Returns a message for `exc` that never holds row values.

    A Postgres error with a SQLSTATE shows only its class and code, and a SQLite error only its name.
    """
    if isinstance(exc, psycopg.Error) and exc.sqlstate:
        return f"{type(exc).__name__} (SQLSTATE {exc.sqlstate})"
    if isinstance(exc, sqlite3.Error):
        # SQLite's message can quote stored text.
        return f"SQLite couldn't read the source ({getattr(exc, 'sqlite_errorname', None) or type(exc).__name__})"
    return str(exc)


if __name__ == "__main__":
    sys.exit(main())
