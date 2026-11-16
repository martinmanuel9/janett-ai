import pytest
from pydantic import ValidationError

from janett_ai.core.generate import PlantedFault
from janett_ai.core.rules.model import Rule, Verdict, load_seed_rules
from janett_ai.core.score import Finding, RequirementScore, score, score_findings


def verdict(rule_id: str, packets: list[int]) -> Verdict:
    return Verdict(
        rule_id=rule_id,
        rule_version=1,
        outcome="fail" if packets else "pass",
        checked=10,
        failed=len(packets),
        packets=packets,
        detail="",
    )


def test_counts_detected_and_false_alarms():
    rules = load_seed_rules()
    planted = [PlantedFault(fault="wrong_version", requirement="UC1.1", packets=[1, 2, 3])]
    verdicts = [verdict("SEED-VERSION", [1, 2, 9]), verdict("SEED-VERSION-CONSISTENT", [2, 3])]
    assert score(verdicts, rules, planted) == [
        RequirementScore(requirement="UC1.1", planted=3, detected=3, false_alarms=1, precision=0.75, recall=1.0)
    ]


def test_missed_fault_scores_zero_detected():
    rules = load_seed_rules()
    planted = [PlantedFault(fault="bad_length", requirement="UC1.4", packets=[5])]
    assert score([verdict("SEED-LENGTH", [])], rules, planted) == [
        RequirementScore(requirement="UC1.4", planted=1, detected=0, false_alarms=0, precision=None, recall=0.0)
    ]


def test_unplanted_requirement_with_false_alarms_gets_a_row():
    rules = load_seed_rules()
    rows = score([verdict("SEED-EXERCISE", [4])], rules, [])
    assert rows == [
        RequirementScore(requirement="UC1.2", planted=0, detected=0, false_alarms=1, precision=0.0, recall=None)
    ]


def test_clean_run_has_no_rows():
    assert score([verdict("SEED-EXERCISE", [])], load_seed_rules(), []) == []


def test_ignores_verdicts_of_unknown_rules():
    rules: list[Rule] = load_seed_rules()
    assert score([verdict("OTHER", [1])], rules, []) == []


def test_error_verdicts_score_nothing():
    rules = load_seed_rules()
    error = Verdict(
        rule_id="SEED-VERSION", rule_version=1, outcome="error", checked=0, failed=0, packets=[], detail="boom"
    )
    planted = [PlantedFault(fault="wrong_version", requirement="UC1.1", packets=[1])]
    assert score([error], rules, planted) == [
        RequirementScore(requirement="UC1.1", planted=1, detected=0, false_alarms=0, precision=None, recall=0.0)
    ]


def test_precision_and_recall():
    planted = [PlantedFault(fault="bad_length", requirement="UC1.4", packets=[3, 4])]
    rows = score_findings([Finding(requirement="UC1.4", packets=[3, 9])], planted)
    assert rows == [
        RequirementScore(requirement="UC1.4", planted=2, detected=1, false_alarms=1, precision=0.5, recall=0.5)
    ]


def test_no_flags_means_no_precision():
    planted = [PlantedFault(fault="bad_length", requirement="UC1.4", packets=[3])]
    rows = score_findings([], planted)
    assert rows is not None
    assert rows[0].precision is None
    assert rows[0].recall == 0.0


def test_false_alarm_only_requirement_has_no_recall():
    rows = score_findings([Finding(requirement="UC1.2", packets=[1])], [])
    assert rows is not None
    assert rows[0].recall is None and rows[0].precision == 0.0


def test_no_ground_truth_returns_none():
    assert score_findings([Finding(requirement="UC1.2", packets=[1])], None) is None


def test_finding_needs_a_packet():
    with pytest.raises(ValidationError):
        Finding(requirement="UC1.2", packets=[])
