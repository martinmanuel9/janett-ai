import sqlite3

import pytest

from janett_ai.core.generate import PlantedFault
from janett_ai.core.rules.model import Rule, Verdict, load_seed_rules
from janett_ai.core.store import Conflict, Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "janett.db")


def _new_rule(rule_id="X-1") -> Rule:
    seed = load_seed_rules()[0]
    return seed.model_copy(update={"id": rule_id, "status": "approved", "author": "llm", "version": 99})


def _count(path, table: str) -> int:
    with sqlite3.connect(path) as conn:
        return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_seeds_on_first_open(tmp_path):
    path = tmp_path / "janett.db"
    s = Store(path)
    assert len(s.approved_rules()) == 7
    assert len(s.rules("approved")) == 7
    assert _count(path, "requirements") == 8
    s.close()
    s2 = Store(path)
    assert len(s2.rules()) == 7
    assert _count(path, "requirements") == 8


def test_lifecycle(store):
    rule = store.add_rule(_new_rule())
    assert (rule.status, rule.version) == ("draft", 1)
    with pytest.raises(Conflict):
        store.set_status("X-1", 1, "approved")
    assert store.set_status("X-1", 1, "reviewed").status == "reviewed"
    assert store.set_status("X-1", 1, "approved").status == "approved"
    assert any(r.id == "X-1" for r in store.approved_rules())


def test_add_rule_versions_increment(store):
    assert store.add_rule(_new_rule()).version == 1
    assert store.add_rule(_new_rule()).version == 2


def test_approved_immutable(store):
    seed_id = load_seed_rules()[0].id
    with pytest.raises(Conflict):
        store.set_status(seed_id, 1, "reviewed")
    edited = load_seed_rules()[0].model_copy(update={"title": "Changed"})
    new = store.edit_rule(seed_id, 1, edited)
    assert (new.version, new.status) == (2, "draft")
    old = next(r for r in store.rules() if r.id == seed_id and r.version == 1)
    assert old.status == "approved"
    assert old.title != "Changed"


def test_edit_draft_in_place(store):
    store.add_rule(_new_rule())
    store.set_status("X-1", 1, "reviewed")
    edited = _new_rule().model_copy(update={"title": "New title"})
    out = store.edit_rule("X-1", 1, edited)
    assert (out.version, out.status, out.title) == (1, "draft", "New title")


def test_capture_round_trip(store):
    planted = [PlantedFault(fault="f", requirement="R", packets=[1, 2])]
    cid = store.add_capture("demo", b"\x00\x01", planted)
    assert store.capture(cid) == ("demo", b"\x00\x01", planted)
    cid2 = store.add_capture("plain", b"x", None)
    assert store.capture(cid2)[2] is None
    assert [c["id"] for c in store.captures()] == [cid, cid2]


def test_run_round_trip(store):
    cid = store.add_capture("demo", b"x", None)
    verdicts = [
        Verdict(rule_id="A", rule_version=1, outcome="fail", checked=3, failed=1, packets=[2], detail="d"),
        Verdict(rule_id="B", rule_version=1, outcome="pass", checked=3, failed=0, packets=[], detail=""),
    ]
    run_id = store.add_run(cid, verdicts)
    got = store.run(run_id)
    assert got["capture_id"] == cid
    assert got["created"]
    assert got["verdicts"] == verdicts


def test_explanation_and_critique(store):
    cid = store.add_capture("demo", b"x", None)
    run_id = store.add_run(cid, [])
    assert store.explanation(run_id, "A") is None
    store.set_explanation(run_id, "A", "one")
    store.set_explanation(run_id, "A", "two")
    assert store.explanation(run_id, "A") == "two"
    store.add_rule(_new_rule())
    store.add_critique("X-1", 1, "revise", ["r1", "r2"])
    assert store.critiques("X-1", 1)[0]["remarks"] == ["r1", "r2"]


def test_spec_pages_is_fts5(tmp_path):
    path = tmp_path / "janett.db"
    Store(path)
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO spec_pages(page, text) VALUES (1, 'entity state pdu')")
        hit = conn.execute("SELECT page FROM spec_pages WHERE spec_pages MATCH 'pdu'").fetchone()
    assert hit == (1,)


def test_meta(store):
    assert store.get_meta("k") is None
    store.set_meta("k", "v")
    store.set_meta("k", "w")
    assert store.get_meta("k") == "w"


def test_spec_pages_replace_and_count(store):
    assert store.spec_page_count() == 0
    store.replace_spec_pages([(1, "alpha beta"), (2, "gamma")])
    assert store.spec_page_count() == 2
    store.replace_spec_pages([(1, "delta")])
    assert store.spec_page_count() == 1


def test_search_spec_ranks_by_bm25(store):
    store.replace_spec_pages([(1, "alpha beta"), (2, "alpha alpha alpha gamma")])
    hits = store.search_spec('"alpha"', 5)
    assert [p for p, _ in hits] == [2, 1]
    assert len(store.search_spec('"alpha"', 1)) == 1
    assert store.search_spec('"nothing"', 5) == []
