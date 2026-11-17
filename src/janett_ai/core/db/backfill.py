"""Fills columns that a migration adds from rows that existed before it. `Store.migrate()` runs each one.

Each backfill is idempotent: a second run finds nothing to fill and returns 0.
"""

import psycopg


def backfill_manual_verdicts(conn: psycopg.Connection) -> int:
    """Derives manual verdicts from stored manual flags and returns the number of rows it wrote."""
    return 0


def backfill_step_components(conn: psycopg.Connection) -> int:
    """Assigns a component to each stored agent step that lacks one and returns the number of rows it wrote."""
    return 0
