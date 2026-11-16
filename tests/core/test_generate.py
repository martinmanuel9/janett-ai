import pytest
from pydantic import ValidationError

from janett_ai.core.capture import read_pcap
from janett_ai.core.generate import FAULTS, PlantedFault, Scenario, generate
from janett_ai.core.records import to_record
from janett_ai.core.rules.evaluate import evaluate
from janett_ai.core.rules.model import load_seed_rules
from janett_ai.core.score import score

DETECTABLE = [f for f in FAULTS if f != "lvc_inconsistent"]


def run(scenario: Scenario):
    data, planted = generate(scenario)
    records = [to_record(d) for d in read_pcap(data).datagrams]
    rules = load_seed_rules()
    return records, planted, evaluate(rules, records), rules


def test_clean_capture_passes():
    records, planted, verdicts, _ = run(Scenario())
    assert planted == []
    assert len(records) == 4 * 10
    assert not [v for v in verdicts if v.outcome == "fail"]


@pytest.mark.parametrize("fault", DETECTABLE)
def test_each_fault_detected(fault):
    _, planted, verdicts, rules = run(Scenario(faults=[fault]))
    assert planted == [PlantedFault(fault=fault, requirement=FAULTS[fault], packets=planted[0].packets)]
    assert planted[0].packets
    rows = {r.requirement: r for r in score(verdicts, rules, planted)}
    row = rows[FAULTS[fault]]
    assert row.planted == len(planted[0].packets)
    assert row.detected == row.planted
    assert row.false_alarms == 0


def test_lvc_inconsistent_is_planted_but_not_seed_detected():
    _, planted, verdicts, rules = run(Scenario(faults=["lvc_inconsistent"]))
    row = {r.requirement: r for r in score(verdicts, rules, planted)}["UC1.5"]
    assert row.planted > 0
    assert row.detected == 0


def test_duplicate_entity_also_trips_site_app_rule():
    _, planted, verdicts, rules = run(Scenario(faults=["duplicate_entity"]))
    rows = {r.requirement: r for r in score(verdicts, rules, planted)}
    assert rows["UC2.1"].planted == 0
    assert rows["UC2.1"].false_alarms > 0


def test_deterministic():
    s = Scenario(seed=7, faults=["version_flip", "lvc_inconsistent", "bad_length"])
    assert generate(s) == generate(s)


def test_seed_changes_planted_packets():
    a = generate(Scenario(seed=1, faults=["bad_length"]))
    b = generate(Scenario(seed=2, faults=["bad_length"]))
    assert a[1] != b[1]


def test_unknown_fault():
    with pytest.raises(ValidationError):
        Scenario(faults=["nope"])


def test_fault_needs_enough_entities():
    with pytest.raises(ValidationError):
        Scenario(entities=2, faults=["wrong_version"])
