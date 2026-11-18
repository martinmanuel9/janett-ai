import psycopg
import pytest
from psycopg.types.json import Jsonb

from janett_ai.core.generate import PlantedFault
from janett_ai.core.ipv6.csv_import import Labels
from janett_ai.core.manual import ManualVerdict
from janett_ai.core.rules.model import Rule, Verdict, load_seed_rules
from janett_ai.core.score import Finding
from janett_ai.core.skills import load_builtin_skills, render_skill
from janett_ai.core.store import Conflict, Store


def _new_rule(rule_id="X-1") -> Rule:
    seed = load_seed_rules()[0]
    return seed.model_copy(update={"id": rule_id, "status": "approved", "author": "llm", "version": 99})


def _connect(pg_conninfo: str, store: Store) -> psycopg.Connection:
    """Opens a plain connection to `store`'s schema, so a test can change rows behind the store's back."""
    return psycopg.connect(pg_conninfo, autocommit=True, options=f"-c search_path={store.search_path}")


def _count(pg_conninfo: str, store: Store, table: str) -> int:
    with _connect(pg_conninfo, store) as conn:
        return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_seeds_on_first_open(make_store, pg_conninfo):
    s = make_store()
    assert len(s.approved_rules("dis")) == 7
    assert len(s.rules("approved")) == 14
    assert _count(pg_conninfo, s, "requirements") == 13
    s.close()
    s2 = make_store(search_path=s.search_path)
    assert len(s2.rules()) == 14
    assert _count(pg_conninfo, s2, "requirements") == 13


def test_migrate_applies_each_file_once(store):
    assert store.migrate() == []


def test_is_empty_counts_seeded_rows(make_store):
    bare = make_store(seed=False)
    assert bare.is_empty()
    bare.set_meta("k", "v")
    assert not bare.is_empty()
    assert not make_store().is_empty()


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


def test_manual_review_round_trip(store):
    capture_id = store.add_capture("a", b"x", None)
    verdicts = [
        ManualVerdict(requirement="UC1.4", packets=[0, 2], verdict="fail", reason="bad length", field="length"),
        ManualVerdict(requirement="UC1.5", packets=[1], verdict="fail", reason="late"),
        ManualVerdict(requirement="UC1.5", packets=[3], verdict="pass"),
    ]
    review_id = store.add_manual_review(capture_id, 90, verdicts)
    review = store.manual_review(review_id)
    assert review["verdicts"] == verdicts
    assert review["flags"] == [
        Finding(requirement="UC1.4", packets=[0, 2], note="bad length"),
        Finding(requirement="UC1.5", packets=[1], note="late"),
    ]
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
        ("concise-writing", 1, "approved"),
        ("header-identification", 1, "approved"),
        ("ipv6-header-check", 1, "approved"),
        ("unique-identification", 1, "approved"),
    ]
    assert all("text" not in r for r in rows)
    assert store.skill("header-identification", 1)["skill"].name == "header-identification"


def test_skill_seed_adds_new_builtin_to_existing_db(make_store, pg_conninfo):
    s = make_store()
    s.close()
    with _connect(pg_conninfo, s) as conn:
        conn.execute("DELETE FROM skills WHERE name = 'unique-identification'")
    s = make_store(search_path=s.search_path)
    assert [r["name"] for r in s.skills()] == [
        "concise-writing",
        "header-identification",
        "ipv6-header-check",
        "unique-identification",
    ]


def test_skill_seed_refreshes_builtin_version_1_and_keeps_its_status(make_store, pg_conninfo):
    s = make_store()
    base = s.skill("header-identification", 1)["skill"]
    s.add_skill(base.model_copy(update={"description": "Edited by a user."}))
    s.close()
    with _connect(pg_conninfo, s) as conn:
        conn.execute(
            "UPDATE skills SET body = %s, status = 'retired' WHERE name = 'header-identification' AND version = 1",
            ("---\nname: header-identification\n---\nOld text from an earlier slice.\n",),
        )
        user_body = conn.execute(
            "SELECT body FROM skills WHERE name = 'header-identification' AND version = 2"
        ).fetchone()[0]
    s = make_store(search_path=s.search_path)
    with _connect(pg_conninfo, s) as conn:
        query = "SELECT version, status, body FROM skills WHERE name = 'header-identification'"
        rows = {v: (status, body) for v, status, body in conn.execute(query)}
    builtin = next(k for k in load_builtin_skills() if k.name == "header-identification")
    assert rows[1] == ("retired", render_skill(builtin))
    assert "## Citations" in rows[1][1]
    assert rows[2] == ("draft", user_body)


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
        {
            "step": 1,
            "kind": "model",
            "content": {"text": "hi"},
            "role": "controller",
            "round": 1,
            "component": "planning",
        },
        {
            "step": 2,
            "kind": "tool",
            "content": {"name": "finish"},
            "role": "controller",
            "round": 1,
            "component": "execution",
        },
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
    store.finish_agent_run(run_id, "done", [], "", None, 1.0)  # one run runs at a time
    default = store.agent_run(_agent_run(store, capture_id))
    assert (default["observer_budget"], default["rounds"], default["critic_model"]) == (8, 1, None)
    assert (default["observer_model"], default["style_name"], default["style_version"]) == (None, None, None)


def test_agent_run_keeps_its_observer_model_and_style(store):
    capture_id = store.add_capture("c.pcap", b"x", None)
    run_id = store.add_agent_run(
        capture_id,
        "UC1.4",
        "header-identification",
        1,
        "ollama:big",
        False,
        observer_model="ollama:small",
        style_name="concise-writing",
        style_version=2,
    )
    run = store.agent_run(run_id)
    assert (run["observer_model"], run["style_name"], run["style_version"]) == ("ollama:small", "concise-writing", 2)


def test_approved_style_is_the_built_in_style_skill(store):
    skill, version = store.approved_style()
    assert (skill.name, skill.kind, version) == ("concise-writing", "style", 1)
    assert store.approved_skill_for("UC1.4")[0].kind == "protocol"


def test_no_approved_style_means_none(store):
    store.set_skill_status("concise-writing", 1, "retired")
    assert store.approved_style() is None


def test_agent_runs_newest_first(store):
    first = _agent_run(store)
    capture_id = store.agent_run(first)["capture_id"]
    store.fail_running_agent_runs("one run runs at a time")
    other = _agent_run(store)
    store.fail_running_agent_runs("one run runs at a time")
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


def test_seed_rules_regain_their_citations(make_store, pg_conninfo):
    first = make_store()
    first.close()
    with _connect(pg_conninfo, first) as conn:
        for rule_id in ("SEED-LENGTH", "SEED6-HOP-LIMIT"):
            (body,) = conn.execute("SELECT body FROM rules WHERE id = %s", (rule_id,)).fetchone()
            stripped = {k: v for k, v in body.items() if k != "citations"}
            conn.execute("UPDATE rules SET body = %s, status = 'retired' WHERE id = %s", (Jsonb(stripped), rule_id))
    store = make_store(search_path=first.search_path)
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


def test_a_failed_seed_closes_the_pool(db_schema, monkeypatch):
    import janett_ai.core.store as store_module

    conninfo, search_path = db_schema
    pools = []
    real_open_pool = store_module.open_pool

    def spy(*args, **kwargs):
        pools.append(real_open_pool(*args, **kwargs))
        return pools[-1]

    def boom(self):
        raise RuntimeError("boom")

    monkeypatch.setattr(store_module, "open_pool", spy)
    monkeypatch.setattr(Store, "seed", boom)
    with pytest.raises(RuntimeError, match="boom"):
        Store(conninfo, search_path=search_path)
    assert len(pools) == 1
    assert pools[0].closed
