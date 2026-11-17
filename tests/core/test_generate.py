import pytest
from pydantic import ValidationError

from janett_ai.core.capture import read_pcap
from janett_ai.core.generate import FAULTS, PlantedFault, Scenario, generate, hello_world
from janett_ai.core.records import capture_records, to_record
from janett_ai.core.requirements import load_requirements
from janett_ai.core.rules.evaluate import evaluate
from janett_ai.core.rules.model import load_seed_rules
from janett_ai.core.score import score


def dis_seeds():
    return [r for r in load_seed_rules() if r.protocol == "dis"]


DETECTABLE = [f for f in FAULTS if f != "lvc_inconsistent"]


def run(scenario: Scenario):
    data, planted = generate(scenario)
    records = [to_record(d) for d in read_pcap(data).datagrams]
    rules = dis_seeds()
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


def _mixed_capture() -> bytes:
    """A clean generated capture with mDNS and NTP datagrams mixed in."""
    from janett_ai.core.capture import Datagram, write_pcap

    data, _ = generate(Scenario())
    dis = read_pcap(data).datagrams
    noise = [
        Datagram(0, dis[0].ts_ns, "10.0.0.50:5353", "224.0.0.251:5353", b"\x00\x00\x84\x00" + b"\x01" * 60),
        Datagram(0, dis[1].ts_ns, "10.0.0.51:123", "10.0.0.52:123", b"\x23" + b"\x02" * 47),
        Datagram(0, dis[2].ts_ns, "10.0.0.51:40000", "10.0.0.52:123", b"\x1b" + b"\x00" * 47),
    ]
    merged = [*dis[:5], *noise, *dis[5:]]
    return write_pcap([Datagram(i, d.ts_ns, d.src, d.dst, d.payload) for i, d in enumerate(merged)])


def test_mixed_capture_has_no_false_failures():
    from janett_ai.core.records import capture_records

    records, non_dis = capture_records(read_pcap(_mixed_capture()))
    assert non_dis == 3
    assert len(records) == 4 * 10
    verdicts = evaluate(dis_seeds(), records)
    assert [v.rule_id for v in verdicts if v.outcome != "pass"] == []


HELLO = [r.id for r in load_requirements("dis") if r.hello_world]


@pytest.mark.parametrize("req", HELLO)
def test_hello_world_plants_one_fault(req):
    scenario, data, planted = hello_world(req)
    records, _ = capture_records(read_pcap(data))
    assert 10 <= len(records) <= 15
    assert scenario.rate_hz == 1
    assert [p.requirement for p in planted] == [req]
    assert len(planted) == 1


@pytest.mark.parametrize("req", [r for r in HELLO if r != "UC1.5"])
def test_hello_world_is_detected_by_seed_rule(req):
    _, data, planted = hello_world(req)
    records, _ = capture_records(read_pcap(data))
    rules = dis_seeds()
    row = {r.requirement: r for r in score(evaluate(rules, records), rules, planted)}[req]
    assert row.planted > 0
    assert row.detected == row.planted


def test_hello_world_is_deterministic():
    assert hello_world("UC1.4")[1] == hello_world("UC1.4")[1]


def test_hello_world_without_fault_raises():
    with pytest.raises(ValueError, match="UC2.3"):
        hello_world("UC2.3")
