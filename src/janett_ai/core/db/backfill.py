"""Fills columns that a migration adds from rows that existed before it. `Store.migrate()` runs each one.

Each backfill is idempotent: a second run finds nothing to fill and returns 0.
"""

import psycopg
from psycopg.rows import tuple_row

from janett_ai.core.agent.components import component_for
from janett_ai.core.manual import merge_flags


def backfill_manual_verdicts(conn: psycopg.Connection) -> int:
    """Derives manual verdicts from stored manual flags and returns the number of rows it wrote.

    Each packet of a flag becomes one `fail` row. The reason is the flag's note, or "No reason recorded"
    when the note is empty. Flags that name the same requirement and packet join their reasons with "; ".
    A review that already has verdicts is left alone.
    """
    # The caller's connection may return dicts, so ask for tuples.
    flags = (
        conn.cursor(row_factory=tuple_row)
        .execute(
            "SELECT review_id, requirement, packets, note FROM manual_flags f "
            "WHERE NOT EXISTS (SELECT 1 FROM manual_verdicts v WHERE v.review_id = f.review_id) ORDER BY f.id"
        )
        .fetchall()
    )
    by_review: dict[int, list[tuple[str, list[int], str]]] = {}
    for review_id, requirement, packets, note in flags:
        by_review.setdefault(review_id, []).append((requirement, packets, note))
    rows = [
        (review_id, requirement, packet, reason)
        for review_id, review_flags in by_review.items()
        for (requirement, packet), reason in merge_flags(review_flags).items()
    ]
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO manual_verdicts (review_id, requirement, packet, verdict, reason) "
            "VALUES (%s, %s, %s, 'fail', %s) ON CONFLICT DO NOTHING",
            rows,
        )
    return len(rows)


def backfill_step_components(conn: psycopg.Connection) -> int:
    """Assigns a component to each stored agent step that lacks one and returns the number of rows it wrote."""
    rows = (
        conn.cursor(row_factory=tuple_row)
        .execute("SELECT run_id, step, kind, content, role FROM agent_steps WHERE component IS NULL")
        .fetchall()
    )
    updates = [(component_for(kind, content, role), run_id, step) for run_id, step, kind, content, role in rows]
    with conn.cursor() as cur:
        cur.executemany("UPDATE agent_steps SET component = %s WHERE run_id = %s AND step = %s", updates)
    return len(updates)
