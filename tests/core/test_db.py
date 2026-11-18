import shutil
import threading

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from janett_ai.core.db import DatabaseConfigError, connect_with_retry, conninfo_from_env, migrate, redact
from janett_ai.core.db.migrate import MigrationError, apply_migrations


def test_conninfo_requires_password():
    with pytest.raises(DatabaseConfigError, match="JANETT_DB_PASSWORD is required"):
        conninfo_from_env({})


def test_conninfo_encodes_password():
    info = conninfo_from_env({"JANETT_DB_PASSWORD": "p@ss/w#rd%"})
    parts = conninfo_to_dict(info)
    assert parts["password"] == "p@ss/w#rd%"
    assert (parts["host"], parts["port"], parts["dbname"], parts["user"]) == ("db", "5432", "postgres", "postgres")


def test_url_override():
    env = {"JANETT_DATABASE_URL": "postgresql://u:pw@h:6543/d", "JANETT_DB_HOST": "ignored"}
    parts = conninfo_to_dict(conninfo_from_env(env))
    assert (parts["host"], parts["port"], parts["dbname"], parts["user"]) == ("h", "6543", "d", "u")


def test_redact_hides_password():
    info = conninfo_from_env({"JANETT_DB_PASSWORD": "p@ss"})
    assert "p@ss" not in redact(info)
    assert "***" in redact(info)
    assert "pw" not in redact("postgresql://u:pw@h/d")


def test_migrations_apply_once(db_schema):
    conninfo, path = db_schema
    assert apply_migrations(conninfo, search_path=path) == [
        "0001_init.sql",
        "0002_standard_requirements.sql",
        "0003_manual_verdicts.sql",
        "0004_step_components.sql",
        "0005_run_observer_style.sql",
    ]
    assert apply_migrations(conninfo, search_path=path) == []
    with psycopg.connect(conninfo, options=f"-c search_path={path}") as conn:
        rows = conn.execute("select name, sha256 from schema_migrations").fetchall()
    assert [r[0] for r in rows] == [
        "0001_init.sql",
        "0002_standard_requirements.sql",
        "0003_manual_verdicts.sql",
        "0004_step_components.sql",
        "0005_run_observer_style.sql",
    ]
    assert len(rows[0][1]) == 64


def test_changed_migration_is_an_error(db_schema, tmp_path, monkeypatch):
    conninfo, path = db_schema
    apply_migrations(conninfo, search_path=path)
    copy = tmp_path / "migrations"
    shutil.copytree(migrate.MIGRATIONS_DIR, copy)
    with (copy / "0001_init.sql").open("a") as f:
        f.write("\n-- edited after it was applied\n")
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", copy)
    with pytest.raises(MigrationError, match="0001_init.sql"):
        apply_migrations(conninfo, search_path=path)


def test_concurrent_migrations_apply_once(db_schema):
    conninfo, path = db_schema
    results: list[list[str]] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(2)

    def run():
        try:
            barrier.wait()
            results.append(apply_migrations(conninfo, search_path=path))
        except BaseException as exc:  # noqa: BLE001 - surfaced by the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert sorted(results) == [
        [],
        [
            "0001_init.sql",
            "0002_standard_requirements.sql",
            "0003_manual_verdicts.sql",
            "0004_step_components.sql",
            "0005_run_observer_style.sql",
        ],
    ]


def test_vector_extension_available(db_schema):
    conninfo, path = db_schema
    with psycopg.connect(conninfo, options=f"-c search_path={path}") as conn:
        assert conn.execute("select '[1,2,3]'::vector").fetchone() is not None


def test_connect_with_retry_waits_for_the_database():
    clock = iter([0.0, 1.0, 2.0, 3.0])
    attempts = []

    def connect():
        attempts.append(1)
        if len(attempts) < 3:
            raise psycopg.OperationalError("not ready")
        return "store"

    slept = []
    assert connect_with_retry(connect, timeout=60, interval=2, sleep=slept.append, clock=lambda: next(clock)) == "store"
    assert (len(attempts), slept) == (3, [2, 2])


def test_connect_with_retry_gives_up_after_the_timeout():
    clock = iter([0.0, 30.0, 61.0])

    def connect():
        raise psycopg.OperationalError("not ready")

    with pytest.raises(psycopg.OperationalError):
        connect_with_retry(connect, timeout=60, interval=2, sleep=lambda _s: None, clock=lambda: next(clock))


def test_connect_with_retry_does_not_hide_other_errors():
    def connect():
        raise MigrationError("bad checksum")

    with pytest.raises(MigrationError):
        connect_with_retry(connect, timeout=60, interval=2, sleep=lambda _s: None)


def test_session_options_ask_for_exact_floats_and_keep_the_conninfos_options():
    from janett_ai.core.db import session_options

    assert session_options("host=db") == "-c extra_float_digits=1"
    assert session_options("host=db options='-c work_mem=8MB'", "s1,extensions") == (
        "-c extra_float_digits=1 -c work_mem=8MB -c search_path=s1,extensions"
    )
