import json
import sqlite3

import pytest

from janett_ai.core.generate import PlantedFault
from janett_ai.core.ipv6.csv_import import Labels
from janett_ai.core.rules.model import Rule, Verdict, load_seed_rules
from janett_ai.core.score import Finding
from janett_ai.core.skills import load_builtin_skills, render_skill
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
    assert len(s.approved_rules("dis")) == 7
    assert len(s.rules("approved")) == 14
    assert _count(path, "requirements") == 13
    s.close()
    s2 = Store(path)
    assert len(s2.rules()) == 14
    assert _count(path, "requirements") == 13


def test_lifecycle(store):
    rule = store.add_rule(_new_rule())
    assert (rule.status, rule.version) == ("draft", 1)
    with pytest.raises(Conflict):
        store.set_status("X-1", 1, "approved")
    assert store.set_status("X-1", 1, "reviewed").status == "reviewed"
    assert store.set_status("X-1", 1, "approved").status == "approved"
    assert any(r.id == "X-1" for r in store.approved_rules("dis"))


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


def test_planted_reads_only_ground_truth(store):
    planted = [PlantedFault(fault="f", requirement="R", packets=[1, 2])]
    assert store.planted(store.add_capture("demo", b"\x00\x01", planted)) == planted
    assert store.planted(store.add_capture("plain", b"x", None)) is None
    with pytest.raises(KeyError):
        store.planted(999)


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


def test_retire_approved_rule(store):
    store.set_status("SEED-LENGTH", 1, "retired")
    assert "SEED-LENGTH" not in {r.id for r in store.approved_rules("dis")}
    assert [r.status for r in store.rules() if r.id == "SEED-LENGTH"] == ["retired"]
    with pytest.raises(Conflict):
        store.set_status("SEED-LENGTH", 1, "approved")
    with pytest.raises(Conflict):
        store.set_status("SEED-LENGTH", 1, "retired")


def test_retire_only_from_approved(store):
    rule = store.add_rule(_new_rule())
    with pytest.raises(Conflict):
        store.set_status(rule.id, rule.version, "retired")
    store.set_status(rule.id, rule.version, "reviewed")
    with pytest.raises(Conflict):
        store.set_status(rule.id, rule.version, "retired")


def test_retiring_latest_version_does_not_revive_older(store):
    seed = store.rules("approved")[0]
    edited = store.edit_rule(seed.id, seed.version, seed)
    store.set_status(seed.id, edited.version, "reviewed")
    store.set_status(seed.id, edited.version, "approved")
    store.set_status(seed.id, edited.version, "retired")
    assert seed.id not in {r.id for r in store.approved_rules("dis")}


def test_edit_retired_rule_adds_a_draft_version(store):
    store.set_status("SEED-LENGTH", 1, "retired")
    seed = next(r for r in store.rules() if r.id == "SEED-LENGTH")
    new = store.edit_rule("SEED-LENGTH", 1, seed)
    assert (new.version, new.status) == (2, "draft")
    assert [r.status for r in store.rules() if r.id == "SEED-LENGTH"] == ["retired", "draft"]


def test_old_database_gains_retired_status(tmp_path):
    path = tmp_path / "old.db"
    Store(path).close()
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("PRAGMA legacy_alter_table = ON")
        conn.execute("ALTER TABLE rules RENAME TO rules_new_x")
        conn.execute(
            "CREATE TABLE rules (id TEXT NOT NULL, version INTEGER NOT NULL, "
            "status TEXT NOT NULL CHECK (status IN ('draft', 'reviewed', 'approved')), "
            "author TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY (id, version))"
        )
        conn.execute("INSERT INTO rules SELECT * FROM rules_new_x")
        conn.execute("DROP TABLE rules_new_x")
    store = Store(path)
    store.add_critique("SEED-LENGTH", 1, "accept", [])
    store.set_status("SEED-LENGTH", 1, "retired")
    assert len(store.approved_rules("dis")) == 6
    assert store.critiques("SEED-LENGTH", 1) == [{"verdict": "accept", "remarks": []}]


def test_manual_review_round_trip(store):
    capture_id = store.add_capture("a", b"x", None)
    flags = [
        Finding(requirement="UC1.4", packets=[0, 2], note="bad length"),
        Finding(requirement="UC1.5", packets=[1]),
    ]
    review_id = store.add_manual_review(capture_id, 90, flags)
    review = store.manual_review(review_id)
    assert review["flags"] == flags
    assert (review["capture_id"], review["seconds"]) == (capture_id, 90)
    assert review["submitted"]
    listed = store.manual_reviews(capture_id)
    assert [r["flag_count"] for r in listed] == [2]
    assert "flags" not in listed[0]
    assert store.manual_reviews(capture_id + 1) == []
    with pytest.raises(KeyError):
        store.manual_review(review_id + 1)


def test_builtin_skills_seeded_approved(store):
    rows = store.skills()
    assert [(r["name"], r["version"], r["status"]) for r in rows] == [
        ("header-identification", 1, "approved"),
        ("ipv6-header-check", 1, "approved"),
        ("unique-identification", 1, "approved"),
    ]
    assert all("text" not in r for r in rows)
    assert store.skill("header-identification", 1)["skill"].name == "header-identification"


def test_skill_seed_adds_new_builtin_to_existing_db(tmp_path):
    path = tmp_path / "janett.db"
    s = Store(path)
    s.close()
    with sqlite3.connect(path) as conn:
        conn.execute("DELETE FROM skills WHERE name = 'unique-identification'")
    s = Store(path)
    assert [r["name"] for r in s.skills()] == ["header-identification", "ipv6-header-check", "unique-identification"]
    s.close()


def test_skill_seed_refreshes_builtin_version_1_and_keeps_its_status(tmp_path):
    path = tmp_path / "janett.db"
    s = Store(path)
    base = s.skill("header-identification", 1)["skill"]
    s.add_skill(base.model_copy(update={"description": "Edited by a user."}))
    s.close()
    with sqlite3.connect(path) as conn:
        conn.execute(
            "UPDATE skills SET body = ?, status = 'retired' WHERE name = 'header-identification' AND version = 1",
            ("---\nname: header-identification\n---\nOld text from an earlier slice.\n",),
        )
        user_body = conn.execute(
            "SELECT body FROM skills WHERE name = 'header-identification' AND version = 2"
        ).fetchone()[0]
    s = Store(path)
    with sqlite3.connect(path) as conn:
        query = "SELECT version, status, body FROM skills WHERE name = 'header-identification'"
        rows = {v: (status, body) for v, status, body in conn.execute(query)}
    builtin = next(k for k in load_builtin_skills() if k.name == "header-identification")
    assert rows[1] == ("retired", render_skill(builtin))
    assert "## Citations" in rows[1][1]
    assert rows[2] == ("draft", user_body)
    s.close()


def test_approved_skill_for(store):
    skill, version = store.approved_skill_for("UC1.4")
    assert (skill.name, version) == ("header-identification", 1)
    assert store.approved_skill_for("UC2.1")[0].name == "unique-identification"
    assert store.approved_skill_for("UC2.3") is None


def test_skill_versions_and_lifecycle(store):
    base = store.skill("header-identification", 1)["skill"]
    v2 = store.add_skill(base.model_copy(update={"description": "Edited."}))
    assert v2 == 2
    assert store.skill("header-identification", 2)["status"] == "draft"
    assert store.approved_skill_for("UC1.4")[1] == 1  # a draft never runs
    with pytest.raises(Conflict):
        store.set_skill_status("header-identification", 2, "approved")
    store.set_skill_status("header-identification", 2, "reviewed")
    assert store.set_skill_status("header-identification", 2, "approved")["status"] == "approved"
    skill, version = store.approved_skill_for("UC1.4")
    assert (version, skill.description) == (2, "Edited.")
    with pytest.raises(Conflict):
        store.set_skill_status("header-identification", 2, "approved")
    with pytest.raises(KeyError):
        store.skill("header-identification", 9)
    with pytest.raises(KeyError):
        store.set_skill_status("nope", 1, "reviewed")


def _agent_run(store, capture_id=None):
    if capture_id is None:
        capture_id = store.add_capture("c.pcap", b"x", None)
    return store.add_agent_run(capture_id, "UC1.4", "header-identification", 1, "fake:m", False)


def test_agent_run_round_trip(store):
    run_id = _agent_run(store)
    assert store.running_agent_run() == run_id
    assert store.add_agent_step(run_id, "model", {"text": "hi"}) == 1
    assert store.add_agent_step(run_id, "tool", {"name": "finish"}) == 2
    running = store.agent_run(run_id)
    assert (running["status"], running["findings"], running["think"]) == ("running", None, False)
    finding = Finding(requirement="UC1.4", packets=[3], rule_id="AI-x", rule_version=1)
    store.finish_agent_run(run_id, "done", [finding], "one finding", None, 1.5)
    run = store.agent_run(run_id)
    assert (run["status"], run["summary"], run["error"], run["seconds"]) == ("done", "one finding", None, 1.5)
    assert run["finished"] is not None
    assert run["findings"] == [finding.model_dump()]
    assert run["steps"] == [
        {"step": 1, "kind": "model", "content": {"text": "hi"}, "role": "controller", "round": 1},
        {"step": 2, "kind": "tool", "content": {"name": "finish"}, "role": "controller", "round": 1},
    ]
    assert store.running_agent_run() is None
    with pytest.raises(KeyError):
        store.agent_run(999)


def test_agent_run_keeps_settings_and_step_roles(store):
    capture_id = store.add_capture("c.pcap", b"x", None)
    run_id = store.add_agent_run(
        capture_id, "UC1.4", "header-identification", 1, "fake:m", False, observer_budget=5, rounds=3, critic_model="c"
    )
    store.add_agent_step(run_id, "observation", {"packet": 4}, role="observer", round=2)
    run = store.agent_run(run_id)
    assert (run["observer_budget"], run["rounds"], run["critic_model"]) == (5, 3, "c")
    assert [(s["kind"], s["role"], s["round"]) for s in run["steps"]] == [("observation", "observer", 2)]
    default = store.agent_run(_agent_run(store, capture_id))
    assert (default["observer_budget"], default["rounds"], default["critic_model"]) == (20, 1, None)


def test_slice_4_agent_runs_gain_settings_and_step_roles(tmp_path):
    path = tmp_path / "old.db"
    store = Store(path)
    run_id = _agent_run(store)
    store.add_agent_step(run_id, "model", {"text": "hi"})
    store.close()
    with sqlite3.connect(path) as conn:
        for table, column in [
            ("agent_steps", "role"),
            ("agent_steps", "round"),
            ("agent_runs", "observer_budget"),
            ("agent_runs", "rounds"),
            ("agent_runs", "critic_model"),
        ]:
            conn.execute(f'ALTER TABLE {table} DROP COLUMN "{column}"')
    store = Store(path)
    run = store.agent_run(run_id)
    assert (run["observer_budget"], run["rounds"], run["critic_model"]) == (20, 1, None)
    assert [(s["role"], s["round"]) for s in run["steps"]] == [("controller", 1)]
    store.close()


def test_agent_runs_newest_first(store):
    first = _agent_run(store)
    capture_id = store.agent_run(first)["capture_id"]
    other = _agent_run(store)
    second = _agent_run(store, capture_id)
    assert [r["id"] for r in store.agent_runs()] == [second, other, first]
    rows = store.agent_runs(capture_id)
    assert [r["id"] for r in rows] == [second, first]
    assert "steps" not in rows[0]


def test_restart_fails_running_runs(store):
    run_id = _agent_run(store)
    assert store.fail_running_agent_runs("interrupted by a restart") == 1
    run = store.agent_run(run_id)
    assert (run["status"], run["error"]) == ("failed", "interrupted by a restart")
    assert store.running_agent_run() is None


_SLICE_3_TABLES = """
CREATE TABLE requirements (
    id TEXT PRIMARY KEY, grp INTEGER NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL, drafting TEXT NOT NULL
);
CREATE TABLE rules (
    id TEXT NOT NULL,
    version INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('draft', 'reviewed', 'approved', 'retired')),
    author TEXT NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (id, version)
);
CREATE TABLE captures (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    pcap BLOB NOT NULL,
    planted TEXT,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE runs (
    id INTEGER PRIMARY KEY,
    capture_id INTEGER NOT NULL REFERENCES captures (id),
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE verdicts (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs (id),
    rule_id TEXT NOT NULL,
    rule_version INTEGER NOT NULL,
    outcome TEXT NOT NULL,
    checked INTEGER NOT NULL,
    failed INTEGER NOT NULL,
    packets TEXT NOT NULL,
    detail TEXT NOT NULL
);
"""


def _slice_3_database(path) -> None:
    dis_seeds = [r for r in load_seed_rules() if r.protocol == "dis"]
    with sqlite3.connect(path) as conn:
        conn.executescript(_SLICE_3_TABLES)
        for rule in dis_seeds:
            # A slice 3 rule body has no "protocol" key.
            body = rule.model_dump_json(exclude={"protocol"})
            conn.execute("INSERT INTO rules VALUES (?, 1, 'approved', 'seed', ?)", (rule.id, body))
        conn.execute("INSERT INTO captures (name, pcap, planted) VALUES ('old', x'00', NULL)")
        planted = '[{"fault": "bad_length", "requirement": "UC1.4", "packets": [1]}]'
        conn.execute("INSERT INTO captures (name, pcap, planted) VALUES ('planted', x'00', ?)", (planted,))
        conn.execute("INSERT INTO runs (capture_id) VALUES (1)")
        conn.execute("INSERT INTO verdicts VALUES (1, 1, 'SEED-LENGTH', 1, 'pass', 3, 0, '[]', '')")


def test_slice_3_database_migrates_to_dis_pcap_captures(tmp_path):
    path = tmp_path / "old.db"
    _slice_3_database(path)
    store = Store(path)
    old, planted = store.captures()
    assert (old["protocol"], old["format"], old["labeled"], old["fault_kinds"]) == ("dis", "pcap", False, [])
    assert planted["fault_kinds"] == ["bad_length"]  # filled from `planted` in place
    assert store.uncounted_captures() == [1, 2]  # the API counts their packets once at startup
    assert store.capture_row(1)["labels"] is None
    assert store.run(1)["verdicts"][0].not_evaluated == 0
    store.close()
    Store(path).close()  # a second open leaves the migrated columns alone


def test_slice_3_database_gains_the_ipv6_seed_rules(tmp_path):
    path = tmp_path / "old.db"
    _slice_3_database(path)
    store = Store(path)
    dis = store.approved_rules("dis")
    assert len(dis) == 7
    assert all(r.protocol == "dis" for r in dis)  # a body without "protocol" reads as DIS
    assert {r.id for r in store.approved_rules("ipv6")} >= {"SEED6-PAYLOAD-LENGTH", "SEED6-HOP-LIMIT"}


def test_seed_rules_regain_their_citations(tmp_path):
    path = tmp_path / "old.db"
    Store(path).close()
    with sqlite3.connect(path) as conn:
        for rule_id in ("SEED-LENGTH", "SEED6-HOP-LIMIT"):
            (body,) = conn.execute("SELECT body FROM rules WHERE id = ?", (rule_id,)).fetchone()
            stripped = {k: v for k, v in json.loads(body).items() if k != "citations"}
            conn.execute("UPDATE rules SET body = ?, status = 'retired' WHERE id = ?", (json.dumps(stripped), rule_id))
    store = Store(path)
    shipped = {r.id: r for r in load_seed_rules()}
    for rule_id in ("SEED-LENGTH", "SEED6-HOP-LIMIT"):
        (stored,) = [r for r in store.rules() if r.id == rule_id]
        assert stored.citations == shipped[rule_id].citations and stored.citations
        assert stored.status == "retired"
        assert stored.model_dump(exclude={"status"}) == shipped[rule_id].model_dump(exclude={"status"})
    store.close()


def test_capture_keeps_protocol_format_and_labels(store):
    labels = Labels(noncompliant=[1], labeled=[0, 1])
    capture_id = store.add_capture("n.csv", b"a,b", None, protocol="ipv6", format="csv", labels=labels)
    row = store.capture_row(capture_id)
    assert (row["protocol"], row["format"], row["labels"]) == ("ipv6", "csv", labels)
    (item,) = store.captures()
    assert (item["protocol"], item["format"], item["labeled"], item["has_planted"]) == ("ipv6", "csv", True, False)


def test_capture_packet_count_is_stored(store):
    counted = store.add_capture("a", b"x", None, packets=12)
    uncounted = store.add_capture("b", b"x", None)
    assert [c["packets"] for c in store.captures()] == [12, 0]
    assert store.uncounted_captures() == [uncounted]
    store.set_capture_packets(uncounted, 3)
    assert store.uncounted_captures() == []
    assert [c["packets"] for c in store.captures()] == [12, 3]
    assert counted != uncounted


def test_capture_listing_names_the_planted_faults(store):
    planted = [
        PlantedFault(fault="bad_length", requirement="UC1.4", packets=[1]),
        PlantedFault(fault="wrong_version", requirement="UC1.1", packets=[2]),
    ]
    store.add_capture("p", b"x", planted)
    assert store.captures()[0]["fault_kinds"] == ["bad_length", "wrong_version"]


def test_not_evaluated_is_stored_with_a_verdict(store):
    capture_id = store.add_capture("a", b"x", None)
    verdict = Verdict(
        rule_id="SEED-LENGTH",
        rule_version=1,
        outcome="not_evaluated",
        checked=0,
        failed=0,
        not_evaluated=4,
        packets=[],
        detail="missing",
    )
    run = store.run(store.add_run(capture_id, [verdict]))
    assert run["verdicts"][0] == verdict


def test_approved_rules_filters_by_protocol(store):
    assert {r.protocol for r in store.approved_rules("ipv6")} == {"ipv6"}
    assert {r.protocol for r in store.approved_rules("dis")} == {"dis"}
