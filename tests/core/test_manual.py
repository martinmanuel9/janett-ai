import pytest
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from janett_ai.core.db.backfill import backfill_manual_verdicts
from janett_ai.core.generate import PlantedFault
from janett_ai.core.ipv6.csv_import import Labels
from janett_ai.core.manual import ManualVerdict
from janett_ai.core.score import score_manual


def test_fail_needs_reason():
    with pytest.raises(ValidationError, match="A fail needs a reason."):
        ManualVerdict(requirement="UC1.4", packets=[1], verdict="fail", reason="   ")


def test_pass_note_optional():
    v = ManualVerdict(requirement="UC1.4", packets=[1], verdict="pass", reason="  ok ")
    assert v.reason == "ok"
    assert ManualVerdict(requirement="UC1.4", packets=[1], verdict="pass").reason == ""


def _flags(store, rows):
    """Adds a review whose flags are `rows` of `(requirement, packets, note)`, with no verdicts."""
    capture_id = store.add_capture("a", b"x", None)
    review_id = store.add_manual_review(capture_id, 5, [])
    with store._tx() as conn:
        for requirement, packets, note in rows:
            conn.execute(
                "INSERT INTO manual_flags (review_id, requirement, packets, note) VALUES (%s, %s, %s, %s)",
                (review_id, requirement, Jsonb(packets), note),
            )
    return review_id


def test_backfill_merges_overlapping_flags(store):
    review_id = _flags(store, [("UC1.4", [4, 5], "a"), ("UC1.4", [4], ""), ("UC1.5", [1], "")])
    with store._tx() as conn:
        assert backfill_manual_verdicts(conn) == 3
    got = {(v.requirement, v.packets[0]): (v.verdict, v.reason) for v in store.manual_review(review_id)["verdicts"]}
    assert got == {
        ("UC1.4", 4): ("fail", "a; No reason recorded"),
        ("UC1.4", 5): ("fail", "a"),
        ("UC1.5", 1): ("fail", "No reason recorded"),
    }


def test_backfill_is_idempotent(store):
    _flags(store, [("UC1.4", [4], "a")])
    with store._tx() as conn:
        assert backfill_manual_verdicts(conn) == 1
    with store._tx() as conn:
        assert backfill_manual_verdicts(conn) == 0
    assert store.migrate() == []
    assert len(store.manual_review(1)["verdicts"]) == 1


def _info(planted=None, labels=None):
    return {"planted": planted, "labels": labels}


def test_score_counts_passes():
    planted = [PlantedFault(fault="bad_length", requirement="UC1.4", packets=[2, 5])]
    verdicts = [
        ManualVerdict(requirement="UC1.4", packets=[3, 5], verdict="pass"),
        ManualVerdict(requirement="UC1.4", packets=[2], verdict="fail", reason="x"),
    ]
    (row,) = score_manual(verdicts, _info(planted))
    assert (row.planted, row.detected, row.false_alarms) == (2, 1, 0)
    assert (row.passed_clean, row.passed_faulty) == (1, 1)


def test_pass_on_an_unplanted_requirement_gets_a_row():
    planted = [PlantedFault(fault="bad_length", requirement="UC1.4", packets=[2])]
    (_, row) = score_manual([ManualVerdict(requirement="UC1.5", packets=[3], verdict="pass")], _info(planted))
    assert (row.requirement, row.passed_clean, row.passed_faulty) == ("UC1.5", 1, 0)


def test_labeled_passes_follow_the_labels():
    labels = Labels(noncompliant=[2, 6], labeled=[1, 2, 3, 6])
    verdicts = [ManualVerdict(requirement="IP6.1", packets=[1, 2, 3, 9], verdict="pass")]
    (row,) = score_manual(verdicts, _info(labels=labels))
    assert (row.passed_clean, row.passed_faulty) == (2, 1)  # 9 has no label


def test_no_ground_truth_no_score():
    assert score_manual([ManualVerdict(requirement="UC1.4", packets=[1], verdict="pass")], _info()) is None
