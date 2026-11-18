import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from janett_ai.cli import main
from janett_ai.core.db import from_sqlite
from janett_ai.core.db.from_sqlite import migrate_from_sqlite
from janett_ai.core.db.migrate import MigrationError
from janett_ai.core.rules.model import load_seed_rules
from janett_ai.core.skills import load_builtin_skills, render_skill
from janett_ai.core.spec import index_pdf, index_rfcs
from janett_ai.core.store import Store
from tests.fixtures.pdf import make_pdf

_DDL = Path(__file__).parents[1] / "fixtures" / "sqlite_slice5.sql"
_PLANTED = [{"fault": "bad_length", "requirement": "UC1.4", "packets": [2, 5]}]


def _source(tmp_path: Path, *, wal: bool = False) -> tuple[Path, sqlite3.Connection]:
    """Creates an empty slice 5 SQLite database and returns its path and an open connection."""
    path = tmp_path / "janett.db"
    conn = sqlite3.connect(path)
    if wal:
        conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(_DDL.read_text())
    return path, conn


def _rule_body(rule_id: str, version: int) -> str:
    rule = load_seed_rules()[0].model_copy(update={"id": rule_id, "version": version, "author": "llm"})
    return json.dumps(rule.model_dump(mode="json"))


def _fill(conn: sqlite3.Connection) -> None:
    """Adds a small workbench history with invented text."""
    conn.executemany(
        "INSERT INTO captures (id, name, pcap, planted, created, protocol, format, labels, packets, fault_kinds) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                3,
                "first.pcap",
                b"\x00\x01first",
                json.dumps(_PLANTED),
                "2026-05-01 10:00:00",
                "dis",
                "pcap",
                None,
                9,
                json.dumps(["bad_length"]),
            ),
            (
                7,
                "second.csv",
                b"a,b\n1,2\n",
                None,
                "2026-05-02 11:30:15",
                "ipv6",
                "csv",
                json.dumps({"noncompliant": [0], "labeled": [0, 1]}),
                1,
                None,
            ),
        ],
    )
    conn.executemany(
        "INSERT INTO rules (id, version, status, author, body) VALUES (?, ?, ?, ?, ?)",
        [("X-1", 1, "retired", "llm", _rule_body("X-1", 1)), ("X-1", 2, "approved", "llm", _rule_body("X-1", 2))],
    )
    skill = load_builtin_skills()[0].model_copy(update={"name": "my-skill", "body": "Do the invented thing.\n"})
    conn.execute(
        "INSERT INTO skills (name, version, status, body) VALUES ('my-skill', 1, 'draft', ?)", (render_skill(skill),)
    )
    conn.execute(
        "INSERT INTO critiques (id, rule_id, rule_version, verdict, remarks) VALUES (4, 'X-1', 2, 'ok', ?)",
        (json.dumps(["Looks fine.", "Cites the right page."]),),
    )
    conn.execute("INSERT INTO runs (id, capture_id, created) VALUES (5, 3, '2026-05-01 10:05:00')")
    conn.execute(
        "INSERT INTO verdicts (id, run_id, rule_id, rule_version, outcome, checked, failed, packets, detail, "
        "not_evaluated) VALUES (6, 5, 'X-1', 2, 'fail', 10, 2, ?, 'Two packets are short.', 1)",
        (json.dumps([2, 5]),),
    )
    conn.execute("INSERT INTO explanations (run_id, rule_id, text) VALUES (5, 'X-1', 'An invented explanation.')")
    conn.execute(
        "INSERT INTO manual_reviews (id, capture_id, seconds, submitted) VALUES (2, 3, 95, '2026-05-01 12:00:00')"
    )
    conn.executemany(
        "INSERT INTO manual_flags (id, review_id, requirement, packets, note) VALUES (?, 2, ?, ?, ?)",
        [(8, "UC1.4", json.dumps([2]), "Short header."), (9, "UC1.5", json.dumps([5, 6]), "Odd field.")],
    )
    conn.execute(
        "INSERT INTO agent_runs (id, capture_id, requirement_id, skill_name, skill_version, model, think, status, "
        "findings, summary, error, created, finished, seconds, observer_budget, rounds, critic_model) "
        "VALUES (11, 3, 'UC1.4', 'header-identification', 1, 'm1', 1, 'done', ?, 'Found one.', NULL, "
        "'2026-05-01 13:00:00', '2026-05-01 13:01:30', 104.81253620702773, 12, 2, 'critic-m')",
        (json.dumps([{"requirement": "UC1.4", "packets": [2], "note": "n"}]),),
    )
    conn.executemany(
        "INSERT INTO agent_steps (run_id, step, kind, content, role, round) VALUES (11, ?, ?, ?, ?, ?)",
        [
            (1, "tool_call", json.dumps({"name": "observe", "args": {"k": 1}}), "observer", 1),
            (2, "answer", json.dumps({"text": "Done."}), "controller", 2),
        ],
    )
    conn.executemany(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        [("spec_sha256", "aa"), ("rfc_sha256", "bb"), ("vec:dis", "bge-m3"), ("ui:theme", "dark")],
    )
    conn.commit()


def _rows(pg_conninfo: str, store: Store, query: str) -> list[tuple]:
    with psycopg.connect(pg_conninfo, options=f"-c search_path={store.search_path}") as conn:
        return conn.execute(query).fetchall()


def test_refuses_nonempty_target(make_store, tmp_path):
    path, conn = _source(tmp_path)
    conn.close()
    with pytest.raises(MigrationError, match="target database isn't empty"):
        migrate_from_sqlite(path, make_store())


def test_copies_every_table_and_keeps_ids(make_store, tmp_path, pg_conninfo):
    path, conn = _source(tmp_path)
    _fill(conn)
    conn.close()
    store = make_store(seed=False)

    counts = migrate_from_sqlite(path, store)

    assert counts["captures"] == (2, 2)
    assert counts["rules"] == (2, 2)
    assert counts["agent_steps"] == (2, 2)
    assert counts["manual_flags"] == (2, 2)
    assert counts["meta"] == (1, 1)
    assert _rows(pg_conninfo, store, "SELECT id FROM captures ORDER BY id") == [(3,), (7,)]
    name, pcap, planted = store.capture(3)
    assert (name, pcap, [p.model_dump() for p in planted]) == ("first.pcap", b"\x00\x01first", _PLANTED)
    assert store.capture_row(7)["labels"].model_dump() == {"noncompliant": [0], "labeled": [0, 1]}
    assert _rows(pg_conninfo, store, "SELECT created FROM captures WHERE id = 7") == [
        (datetime(2026, 5, 2, 11, 30, 15, tzinfo=UTC),)
    ]
    assert [(r.id, r.version, r.status) for r in store.rules() if r.id == "X-1"] == [
        ("X-1", 1, "retired"),
        ("X-1", 2, "approved"),
    ]
    assert store.critiques("X-1", 2) == [{"verdict": "ok", "remarks": ["Looks fine.", "Cites the right page."]}]
    run = store.run(5)
    assert (run["created"], run["verdicts"][0].packets, run["verdicts"][0].not_evaluated) == (
        "2026-05-01 10:05:00",
        [2, 5],
        1,
    )
    assert store.explanation(5, "X-1") == "An invented explanation."
    review = store.manual_review(2)
    assert (review["seconds"], review["submitted"]) == (95, "2026-05-01 12:00:00")
    assert [(f.requirement, f.packets, f.note) for f in review["flags"]] == [
        ("UC1.4", [2], "Short header."),
        ("UC1.5", [5, 6], "Odd field."),
    ]
    agent = store.agent_run(11)
    assert (agent["think"], agent["seconds"], agent["finished"], agent["rounds"], agent["critic_model"]) == (
        True,
        104.81253620702773,  # 17 significant digits: the Supabase image rounds float output to 15 by default
        "2026-05-01 13:01:30",
        2,
        "critic-m",
    )
    assert [(s["step"], s["role"], s["round"], s["content"]) for s in agent["steps"]] == [
        (1, "observer", 1, {"name": "observe", "args": {"k": 1}}),
        (2, "controller", 2, {"text": "Done."}),
    ]
    assert store.skill("my-skill", 1)["status"] == "draft"
    assert store.get_meta("ui:theme") == "dark"
    assert store.add_capture("third.pcap", b"x", None) == 8
    assert _rows(pg_conninfo, store, "SELECT max(id) FROM agent_runs")[0][0] == 11


def test_fills_columns_an_older_source_lacks(make_store, tmp_path):
    path, conn = _source(tmp_path)
    for table, column in [
        ("captures", "protocol"),
        ("captures", "format"),
        ("captures", "labels"),
        ("captures", "packets"),
        ("captures", "fault_kinds"),
        ("verdicts", "not_evaluated"),
        ("agent_runs", "observer_budget"),
        ("agent_runs", "rounds"),
        ("agent_runs", "critic_model"),
        ("agent_steps", "role"),
        ("agent_steps", "round"),
    ]:
        conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    conn.execute(
        "INSERT INTO captures (id, name, pcap, planted) VALUES (1, 'old.pcap', x'00', ?)", (json.dumps(_PLANTED),)
    )
    conn.execute(
        "INSERT INTO agent_runs (id, capture_id, requirement_id, skill_name, skill_version, model, think, status) "
        "VALUES (1, 1, 'UC1.4', 'header-identification', 1, 'm1', 0, 'failed')"
    )
    conn.execute("INSERT INTO agent_steps (run_id, step, kind, content) VALUES (1, 1, 'answer', '{}')")
    conn.commit()
    conn.close()
    store = make_store(seed=False)

    migrate_from_sqlite(path, store)

    info = store.capture_info(1)
    assert (info["protocol"], info["format"], info["labels"]) == ("dis", "pcap", None)
    assert store.captures()[0]["fault_kinds"] == ["bad_length"]
    agent = store.agent_run(1)
    assert (agent["think"], agent["observer_budget"], agent["rounds"], agent["critic_model"]) == (False, 20, 1, None)
    assert [(s["role"], s["round"]) for s in agent["steps"]] == [("controller", 1)]


def test_includes_wal_rows(make_store, tmp_path):
    path, conn = _source(tmp_path, wal=True)
    conn.execute("INSERT INTO captures (id, name, pcap) VALUES (1, 'in-wal.pcap', x'01')")
    conn.commit()
    try:
        assert (tmp_path / "janett.db-wal").stat().st_size > 0
        store = make_store(seed=False)
        migrate_from_sqlite(path, store)
        assert store.capture(1)[0] == "in-wal.pcap"
    finally:
        conn.close()


def test_bad_json_aborts_without_values(make_store, tmp_path):
    path, conn = _source(tmp_path)
    _fill(conn)
    conn.execute("UPDATE agent_steps SET content = '{bad' WHERE step = 2")
    conn.commit()
    conn.close()
    store = make_store(seed=False)

    with pytest.raises(MigrationError) as info:
        migrate_from_sqlite(path, store)

    message = str(info.value)
    assert "agent_steps" in message and "step=2" in message and "content" in message
    assert "{bad" not in message
    assert store.is_empty()


def test_missing_parent_aborts(make_store, tmp_path):
    path, conn = _source(tmp_path)
    conn.execute("INSERT INTO runs (id, capture_id) VALUES (1, 99)")
    conn.commit()
    conn.close()
    store = make_store(seed=False)

    with pytest.raises(MigrationError, match=r"runs id=1 capture_id"):
        migrate_from_sqlite(path, store)
    assert store.is_empty()


def test_unknown_source_table_aborts(make_store, tmp_path):
    path, conn = _source(tmp_path)
    conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, text TEXT)")
    conn.commit()
    conn.close()

    with pytest.raises(MigrationError, match="notes"):
        migrate_from_sqlite(path, make_store(seed=False))


def test_capture_bytes_verified(make_store, tmp_path, monkeypatch):
    path, conn = _source(tmp_path)
    _fill(conn)
    conn.close()
    store = make_store(seed=False)
    write = from_sqlite._insert_rows

    def corrupt(conn, table, columns, rows):
        if table == "captures":
            at = columns.index("pcap")
            rows = [(*r[:at], r[at] + b"!", *r[at + 1 :]) if r[0] == 7 else r for r in rows]
        write(conn, table, columns, rows)

    monkeypatch.setattr(from_sqlite, "_insert_rows", corrupt)

    with pytest.raises(MigrationError, match=r"captures id=7 pcap"):
        migrate_from_sqlite(path, store)
    assert store.is_empty()


def test_index_markers_not_copied(make_store, tmp_path):
    path, conn = _source(tmp_path)
    _fill(conn)
    conn.execute("INSERT INTO spec_pages (page, corpus, text) VALUES ('1', 'dis', 'An invented page.')")
    conn.commit()
    conn.close()
    store = make_store(seed=False)

    migrate_from_sqlite(path, store)

    assert [store.get_meta(k) for k in ("spec_sha256", "rfc_sha256", "vec:dis", "ui:theme")] == [
        None,
        None,
        None,
        "dark",
    ]
    assert store.spec_page_count("dis") == 0


def test_seeds_after_import(make_store, tmp_path):
    path, conn = _source(tmp_path)
    _fill(conn)
    conn.close()
    store = make_store(seed=False)

    migrate_from_sqlite(path, store)

    names = {s["name"] for s in store.skills()}
    assert {s.name for s in load_builtin_skills()} <= names
    assert "my-skill" in names
    assert len(store.rules("approved")) >= 14


def test_cli_prints_counts(make_store, tmp_path, pg_conninfo, monkeypatch, capsys):
    path, conn = _source(tmp_path)
    _fill(conn)
    conn.close()
    target = make_store(migrate=True, seed=False)
    monkeypatch.setenv(
        "JANETT_DATABASE_URL", make_conninfo(pg_conninfo, options=f"-c search_path={target.search_path}")
    )

    assert main(["migrate-sqlite", "--from", str(path)]) == 0

    out = capsys.readouterr().out.splitlines()
    assert "captures: 2 → 2" in out and "meta: 1 → 1" in out
    assert target.capture(7)[0] == "second.csv"


def test_cli_exits_1_on_error(make_store, tmp_path, pg_conninfo, monkeypatch, capsys):
    target = make_store()
    monkeypatch.setenv(
        "JANETT_DATABASE_URL", make_conninfo(pg_conninfo, options=f"-c search_path={target.search_path}")
    )

    assert main(["migrate-sqlite", "--from", str(tmp_path / "missing.db")]) == 1
    assert "no SQLite database" in capsys.readouterr().err


def test_text_that_isnt_utf8_aborts_without_values(make_store, tmp_path, pg_conninfo, monkeypatch, capsys):
    path, conn = _source(tmp_path)
    marker = b"Invented-marker-text"
    conn.execute("INSERT INTO captures (id, name, pcap) VALUES (1, CAST(? AS TEXT), x'00')", (marker + b"\xff",))
    conn.commit()
    conn.close()
    store = make_store(seed=False)

    with pytest.raises(MigrationError) as info:
        migrate_from_sqlite(path, store)
    assert "captures id=1 name: isn't valid UTF-8" in str(info.value)
    assert "marker" not in str(info.value)
    assert store.is_empty()

    monkeypatch.setenv("JANETT_DATABASE_URL", make_conninfo(pg_conninfo, options=f"-c search_path={store.search_path}"))
    assert main(["migrate-sqlite", "--from", str(path)]) == 1
    output = capsys.readouterr()
    assert "isn't valid UTF-8" in output.err
    assert "marker" not in output.err + output.out


def test_nul_in_json_aborts_with_key(make_store, tmp_path):
    path, conn = _source(tmp_path)
    _fill(conn)
    conn.execute("""UPDATE agent_steps SET content = '{"text": "a\\u0000b"}' WHERE step = 2""")
    conn.commit()
    conn.close()
    store = make_store(seed=False)

    with pytest.raises(MigrationError, match=r"agent_steps run_id=11, step=2 content: holds a NUL"):
        migrate_from_sqlite(path, store)
    assert store.is_empty()


@pytest.mark.parametrize("content", [b"", None])
def test_source_without_core_tables_aborts(make_store, tmp_path, content):
    path = tmp_path / "other.db"
    if content is None:
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    else:
        path.write_bytes(content)
    store = make_store(seed=False)

    with pytest.raises(MigrationError, match="lacks the requirements, rules, captures tables"):
        migrate_from_sqlite(path, store)
    assert store.is_empty()


def test_both_corpora_rebuild_after_migration(make_store, tmp_path):
    path, conn = _source(tmp_path)
    _fill(conn)
    conn.execute("INSERT INTO spec_pages (page, corpus, text) VALUES ('1', 'dis', 'An invented page.')")
    conn.execute("INSERT INTO spec_pages (page, corpus, text) VALUES ('8200 §1', 'ipv6', 'An invented section.')")
    conn.commit()
    conn.close()
    store = make_store(seed=False)
    pdf = tmp_path / "spec.pdf"
    pdf.write_bytes(make_pdf(["entity state basics", "the protocol family field"]))

    migrate_from_sqlite(path, store)

    assert index_pdf(store, pdf) == 2
    assert index_rfcs(store) > 0
    assert store.spec_page_count("dis") == 2 and store.chunk_count("dis") > 0
    assert store.spec_page_count("ipv6") > 1 and store.chunk_count("ipv6") > 0
    assert store.get_meta("spec_sha256") and store.get_meta("rfc_sha256")
