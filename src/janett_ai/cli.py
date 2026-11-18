"""The `janett` command line."""

import argparse
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path

import psycopg

from janett_ai.core.db import DatabaseConfigError, conninfo_from_env
from janett_ai.core.db.from_sqlite import MigrationError, migrate_from_sqlite
from janett_ai.core.standard import ImportFailure, parse_export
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
    imp = commands.add_parser(
        "import-requirements",
        help="Import dis-janett's standard requirements from JSON lines on stdin.",
        description="Import standard requirements from JSON lines on stdin, as "
        "scripts/import-standard-requirements.sh writes them. Writes all rows or none.",
    )
    imp.add_argument("source", choices=["-"], help="Read stdin.")
    args = parser.parse_args(argv)
    if args.command == "import-requirements":
        return _import_requirements(sys.stdin)
    return _migrate_sqlite(args.source)


def _import_requirements(lines) -> int:
    try:
        rows = parse_export(lines)
    except ImportFailure as exc:
        print(f"janett: the import failed: {exc}", file=sys.stderr)
        return 1
    if not rows:
        print("janett: the export holds no requirements", file=sys.stderr)
        return 1
    try:
        store = Store(conninfo_from_env(), seed=False)
    except (DatabaseConfigError, psycopg.Error) as exc:
        print(f"janett: can't open the Postgres database: {_describe(exc)}", file=sys.stderr)
        return 1
    try:
        counts = store.upsert_standard_requirements(rows)
    except psycopg.Error as exc:
        print(f"janett: the import failed: {_describe(exc)}", file=sys.stderr)
        return 1
    finally:
        store.close()
    for key, n in sorted(counts.items()):
        print(f"{key}: {n}")
    print(f"{len(rows)} standard requirements imported")
    _request_embeddings()
    return 0


def _request_embeddings() -> None:
    """Asks the API to embed the new rows now. Best effort: the worker also wakes every 60 s."""
    headers = {"X-API-Key": os.environ["JANETT_API_KEY"]} if os.environ.get("JANETT_API_KEY") else {}
    request = urllib.request.Request("http://localhost:8000/embeddings/refresh", method="POST", headers=headers)
    try:
        urllib.request.urlopen(request, timeout=5).close()
    except (urllib.error.URLError, OSError):
        print("janett: couldn't reach the API; embeddings start within 60 s", file=sys.stderr)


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
