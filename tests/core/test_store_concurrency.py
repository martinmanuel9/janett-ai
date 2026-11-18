"""The store keeps its guarantees when threads race on one database."""

import re
import threading
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from janett_ai.core.rules.model import load_seed_rules
from janett_ai.core.store import Conflict


def _race(*targets):
    """Runs each target in its own thread, released together, and returns each one's result or exception."""
    barrier = threading.Barrier(len(targets))
    results: list = [None] * len(targets)

    def run(i, target):
        barrier.wait()
        try:
            results[i] = target()
        except Exception as exc:  # noqa: BLE001 - the test inspects what each thread raised
            results[i] = exc

    threads = [threading.Thread(target=run, args=(i, t)) for i, t in enumerate(targets)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return results


def _new_rule(rule_id="X-RACE"):
    seed = load_seed_rules()[0]
    return seed.model_copy(update={"id": rule_id, "author": "llm"})


def test_two_rule_versions_get_distinct_numbers(store):
    first = store.add_rule(_new_rule()).version
    results = _race(lambda: store.add_rule(_new_rule()), lambda: store.add_rule(_new_rule()))
    assert {r.version for r in results} == {first + 1, first + 2}


def test_edit_after_approve_conflicts(store, monkeypatch):
    """B reads the reviewed rule, A approves it, then B's write finds the status changed and raises `Conflict`."""
    rule = store.add_rule(_new_rule())
    store.set_status(rule.id, rule.version, "reviewed")
    b_read, a_done = threading.Event(), threading.Event()
    read = store._rule

    def pausing_read(conn, rule_id, version):
        found = read(conn, rule_id, version)
        if threading.current_thread().name == "editor":
            b_read.set()
            assert a_done.wait(10)
        return found

    monkeypatch.setattr(store, "_rule", pausing_read)
    outcome: dict = {}

    def edit():
        try:
            outcome["edit"] = store.edit_rule(rule.id, rule.version, rule.model_copy(update={"title": "Edited"}))
        except Conflict as exc:
            outcome["edit"] = exc

    editor = threading.Thread(target=edit, name="editor")
    editor.start()
    assert b_read.wait(10)
    approved = store.set_status(rule.id, rule.version, "approved")
    a_done.set()
    editor.join(10)

    assert approved.status == "approved"
    assert isinstance(outcome["edit"], Conflict)
    (stored,) = [r for r in store.rules() if r.id == rule.id]
    assert (stored.status, stored.title) == ("approved", rule.title)


def test_edit_and_approve_race_never_changes_an_approved_rule(store):
    rule = store.add_rule(_new_rule())
    store.set_status(rule.id, rule.version, "reviewed")
    edited = rule.model_copy(update={"title": "Edited"})
    approve, edit = _race(
        lambda: store.set_status(rule.id, rule.version, "approved"),
        lambda: store.edit_rule(rule.id, rule.version, edited),
    )
    for row in store.rules():
        if row.id == rule.id and row.status == "approved":
            assert row.title == rule.title
    if isinstance(approve, Conflict):
        assert not isinstance(edit, Exception)  # the edit won, so the rule went back to draft


def test_second_running_run_conflicts(store):
    capture_id = store.add_capture("c.pcap", b"x", None)

    def start():
        return store.add_agent_run(capture_id, "UC1.4", "header-identification", 1, "fake:m", False)

    results = _race(start, start)
    ids = [r for r in results if isinstance(r, int)]
    conflicts = [r for r in results if isinstance(r, Conflict)]
    assert len(ids) == 1 and len(conflicts) == 1
    assert str(conflicts[0]) == "an agent run is already running"
    assert store.running_agent_run() == ids[0]


def test_step_numbers_are_unique_under_threads(store):
    capture_id = store.add_capture("c.pcap", b"x", None)
    run_id = store.add_agent_run(capture_id, "UC1.4", "header-identification", 1, "fake:m", False)

    def append():
        return [store.add_agent_step(run_id, "model", {"text": "hi"}) for _ in range(25)]

    results = _race(append, append, append, append)
    assert sorted(n for numbers in results for n in numbers) == list(range(1, 101))
    assert [s["step"] for s in store.agent_run(run_id)["steps"]] == list(range(1, 101))


def test_add_agent_step_to_a_missing_run_is_a_key_error(store):
    with pytest.raises(KeyError):
        store.add_agent_step(999, "model", {})


def test_timestamps_keep_their_format(make_store, pg_conninfo, monkeypatch):
    """Timestamps come back in UTC even when the session's time zone is elsewhere."""
    monkeypatch.setenv("PGTZ", "Asia/Kolkata")
    with psycopg.connect(pg_conninfo) as conn:
        assert conn.execute("show timezone").fetchone()[0] == "Asia/Kolkata"
    store = make_store()
    before = datetime.now(UTC)
    store.add_capture("c.pcap", b"x", None)
    (capture,) = store.captures()
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", capture["created"])
    created = datetime.strptime(capture["created"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    assert abs(created - before) < timedelta(minutes=1)
