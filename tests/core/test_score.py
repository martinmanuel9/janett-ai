import pytest
from pydantic import ValidationError

from janett_ai.core.generate import PlantedFault
from janett_ai.core.ipv6.csv_import import Labels
from janett_ai.core.rules.model import Rule, Verdict, load_seed_rules
from janett_ai.core.score import Finding, RequirementScore, score, score_findings, score_labels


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


def test_score_labels_counts_only_labeled_packets():
    labels = Labels(noncompliant=[1, 2, 3], labeled=[0, 1, 2, 3, 4])
    # 1 and 2 are caught, 4 is a false alarm, and 7 is unlabeled so it counts as neither.
    assert score_labels({1, 2, 4, 7}, labels) == RequirementScore(
        requirement="IP6.*", planted=3, detected=2, false_alarms=1, precision=2 / 3, recall=2 / 3
    )


def test_score_labels_with_nothing_flagged():
    row = score_labels(set(), Labels(noncompliant=[1], labeled=[0, 1]))
    assert (row.planted, row.detected, row.false_alarms, row.precision, row.recall) == (1, 0, 0, None, 0.0)


def test_inconclusive_packets_are_neither_found_nor_missed():
    planted = [PlantedFault(fault="bad_length", requirement="UC1.4", packets=[1, 2])]
    findings = [
        Finding(requirement="UC1.4", packets=[1]),
        Finding(requirement="UC1.4", packets=[2], status="inconclusive", reason="Quote needs the DIS spec"),
    ]
    assert score_findings(findings, planted) == [
        RequirementScore(
            requirement="UC1.4", planted=1, detected=1, false_alarms=0, precision=1.0, recall=1.0, inconclusive=1
        )
    ]


def test_a_confirmed_finding_outweighs_an_inconclusive_one_on_the_same_packet():
    planted = [PlantedFault(fault="bad_length", requirement="UC1.4", packets=[1])]
    findings = [
        Finding(requirement="UC1.4", packets=[1], status="inconclusive"),
        Finding(requirement="UC1.4", packets=[1]),
    ]
    (row,) = score_findings(findings, planted)
    assert (row.planted, row.detected, row.inconclusive) == (1, 1, 0)


def test_an_inconclusive_false_alarm_is_not_a_false_alarm():
    (row,) = score_findings([Finding(requirement="UC1.2", packets=[4], status="inconclusive")], [])
    assert (row.planted, row.detected, row.false_alarms, row.inconclusive) == (0, 0, 0, 1)


def test_score_labels_sets_inconclusive_packets_aside():
    labels = Labels(noncompliant=[1, 2, 3], labeled=[0, 1, 2, 3, 4])
    row = score_labels({1}, labels, inconclusive={2, 4, 7})
    assert (row.planted, row.detected, row.false_alarms, row.inconclusive) == (2, 1, 0, 2)


def test_findings_default_to_confirmed():
    finding = Finding(requirement="UC1.2", packets=[1])
    assert (finding.status, finding.reason) == ("confirmed", "")
