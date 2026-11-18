"""Standard requirement import: parsing, manifest, atomic upsert, vectors, and the current view."""

import hashlib
import io
import json

import psycopg
import pytest

from janett_ai import cli
from janett_ai.core.standard import ImportFailure, StandardRequirement, manifest_digest, parse_export


def _row(rid: str = "REQ-1", revision: int = 1, text: str = "The invented system shall do a thing.", **kw):
    fields = {"level": "shall", "status": "approved"} | kw
    return StandardRequirement(requirement_id=rid, revision=revision, text=text, **fields)


def _export(rows: list[StandardRequirement], **manifest) -> list[str]:
    lines = [r.model_dump_json() + "\n" for r in rows]
    body = {"manifest": True, "count": len(rows), "sha256": manifest_digest(rows)} | manifest
    return [*lines, json.dumps(body) + "\n"]


def test_parse_accepts_valid_export():
    rows = [_row("A §1 R1"), _row("B é2 R2", 2)]
    assert parse_export(_export(rows)) == rows


def test_missing_manifest_fails():
    with pytest.raises(ImportFailure, match="no manifest"):
        parse_export(_export([_row()])[:-1])


def test_count_mismatch_fails():
    with pytest.raises(ImportFailure, match="counts"):
        parse_export(_export([_row()], count=2))


def test_digest_mismatch_fails():
    with pytest.raises(ImportFailure, match="sha256"):
        parse_export(_export([_row()], sha256="0" * 64))


def test_errors_never_echo_text():
    bad = json.dumps(
        {"requirement_id": "REQ-9", "revision": 1, "text": "SECRET SENTENCE", "level": "must", "status": "approved"}
    )
    with pytest.raises(ImportFailure) as caught:
        parse_export([bad + "\n"])
    message = str(caught.value)
    assert "SECRET SENTENCE" not in message and "must" not in message
    assert "line 1" in message and "REQ-9" in message and "literal_error" in message and "level" in message


def test_errors_never_echo_invalid_json():
    with pytest.raises(ImportFailure) as caught:
        parse_export(['{"text": "SECRET SENTENCE\n'])
    assert "SECRET" not in str(caught.value)


def test_digest_matches_sql_for_non_ascii_rows(store):
    rows = [
        _row("Z §4.6.3 R10", 1, "Invented é text."),
        _row("a §1 R1", 2, "Second § sentence."),
        _row("Z §4.6.3 R10", 10),
    ]
    with store._tx() as conn:
        conn.execute("create temp table t (requirement_id text, revision int, text text)")
        for r in rows:
            conn.execute("insert into t values (%s, %s, %s)", (r.requirement_id, r.revision, r.text))
        sql_digest = conn.execute(
            "select encode(sha256(convert_to(string_agg(requirement_id || E'\\t' || revision || E'\\t' || text || E'\\n',"
            " '' order by requirement_id collate \"C\", revision), 'UTF8')), 'hex') as d from t"
        ).fetchone()["d"]
    assert manifest_digest(rows) == sql_digest


def test_upsert_returns_counts_and_sets_hash(store):
    rows = [
        _row("A"),
        _row("B", level="may"),
        _row("C", text="x", level="should", status="draft"),
    ]
    counts = store.upsert_standard_requirements(rows)
    assert counts == {"level:shall": 1, "level:may": 1, "level:should": 1, "status:approved": 2, "status:draft": 1}
    with store._tx() as conn:
        got = conn.execute("select embed_hash from standard_requirements where requirement_id = 'C'").fetchone()
    assert got["embed_hash"] == hashlib.sha256(b"x").hexdigest()


def test_upsert_is_atomic(store):
    bad = _row("B").model_copy(update={"level": "must"})  # bypasses validation; the table's check rejects it
    with pytest.raises(psycopg.Error):
        store.upsert_standard_requirements([_row("A"), bad])
    assert store.chunk_count("standard") == 0


def test_reimport_changed_text_drops_vectors(store):
    store.upsert_standard_requirements([_row("A"), _row("B")])
    pending = store.pending_embeddings("standard", "m")
    assert [key for key, _, _ in pending] == ["A@1", "B@1"]
    store.publish_embeddings("standard", "m", [(k, h, [0.1] * 1024) for k, _, h in pending])
    assert store.pending_embeddings("standard", "m") == []
    store.upsert_standard_requirements([_row("A"), _row("B", text="Changed invented text.")])
    assert [key for key, _, _ in store.pending_embeddings("standard", "m")] == ["B@1"]
    with store._tx() as conn:
        left = conn.execute("select requirement_id from standard_requirement_embeddings").fetchall()
    assert [r["requirement_id"] for r in left] == ["A"]


def test_publish_skips_stale_hash(store):
    store.upsert_standard_requirements([_row("A")])
    assert store.publish_embeddings("standard", "m", [("A@1", "stale", [0.1] * 1024)]) == 0


def test_current_view_picks_highest_revision(store):
    store.upsert_standard_requirements([_row("A", 1), _row("A", 10, "Newer invented text."), _row("B", 2)])
    with store._tx() as conn:
        rows = conn.execute("select requirement_id, revision from standard_requirements_current order by 1").fetchall()
    assert [(r["requirement_id"], r["revision"]) for r in rows] == [("A", 10), ("B", 2)]


def test_cli_rejects_empty_input(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert cli.main(["import-requirements", "-"]) == 1
    assert "no manifest" in capsys.readouterr().err
