"""The IPv6 fault generator, hello worlds, and seed rules."""

from pathlib import Path

import pytest

from janett_ai.core.generate import PlantedFault
from janett_ai.core.ipv6.csv_import import ipv6_csv_records
from janett_ai.core.ipv6.generate import IPV6_FAULTS, generate_ipv6, ipv6_hello_world, notebook_example
from janett_ai.core.ipv6.packets import ipv6_records
from janett_ai.core.requirements import load_requirements
from janett_ai.core.rules.evaluate import evaluate
from janett_ai.core.rules.model import load_seed_rules
from janett_ai.core.score import score

IPV6_SEEDS = [r for r in load_seed_rules() if r.protocol == "ipv6"]
PCAP_FAULTS = [f for f in IPV6_FAULTS if f != "field_overflow"]


def _records(fmt: str, data: bytes) -> list[dict]:
    if fmt == "pcap":
        return ipv6_records(data)[0]
    return ipv6_csv_records(data)[0]


def test_seed_rules_are_the_seven_approved_ipv6_rules() -> None:
    assert [r.id for r in IPV6_SEEDS] == [
        "SEED6-VERSION",
        "SEED6-TRAFFIC-CLASS",
        "SEED6-FLOW-LABEL",
        "SEED6-HOP-LIMIT",
        "SEED6-SRC-NOT-MULTICAST",
        "SEED6-PAYLOAD-LENGTH",
        "SEED6-NEXT-HEADER",
    ]
    assert all(r.status == "approved" and r.author == "seed" and r.applies_to is None for r in IPV6_SEEDS)
    assert {r.id: r.cites for r in IPV6_SEEDS}["SEED6-HOP-LIMIT"] == ["IP6.2"]


def test_fault_table() -> None:
    assert IPV6_FAULTS == {
        "version_not_6": "IP6.1",
        "field_overflow": "IP6.2",
        "multicast_source": "IP6.3",
        "payload_length_mismatch": "IP6.4",
        "next_header_mismatch": "IP6.5",
    }


def test_clean_capture_passes_every_rule() -> None:
    data, planted = generate_ipv6()
    records, other = ipv6_records(data)
    assert planted == []
    assert (len(records), other) == (12, 0)
    verdicts = evaluate(IPV6_SEEDS, records, "ipv6")
    assert [v.outcome for v in verdicts] == ["pass"] * 7
    assert all(v.failed == 0 and v.not_evaluated == 0 for v in verdicts)


def test_clean_capture_mixes_transports() -> None:
    records, _ = ipv6_records(generate_ipv6()[0])
    assert {r["upper_protocol"] for r in records} == {6, 17, 58}
    assert {r["hop_limit"] for r in records} == {64}


@pytest.mark.parametrize("fault", PCAP_FAULTS)
def test_each_pcap_fault_is_flagged_exactly(fault: str) -> None:
    data, planted = generate_ipv6(faults=[fault], seed=3)
    assert len(planted) == 1 and planted[0].requirement == IPV6_FAULTS[fault]
    verdicts = evaluate(IPV6_SEEDS, ipv6_records(data)[0], "ipv6")
    (row,) = score(verdicts, IPV6_SEEDS, planted)
    assert (row.planted, row.detected, row.false_alarms, row.recall) == (1, 1, 0, 1.0)


def test_all_faults_land_on_distinct_packets() -> None:
    data, planted = generate_ipv6(faults=PCAP_FAULTS, seed=5)
    packets = [p for f in planted for p in f.packets]
    assert len(set(packets)) == len(packets) == 4
    rows = score(evaluate(IPV6_SEEDS, ipv6_records(data)[0], "ipv6"), IPV6_SEEDS, planted)
    assert all(r.recall == 1.0 and r.false_alarms == 0 for r in rows)


def test_field_overflow_is_csv_only() -> None:
    with pytest.raises(ValueError, match="CSV"):
        generate_ipv6(faults=["field_overflow"])


def test_unknown_fault_raises() -> None:
    with pytest.raises(ValueError, match="nope"):
        generate_ipv6(faults=["nope"])


def test_same_seed_same_bytes() -> None:
    assert generate_ipv6(faults=PCAP_FAULTS, seed=2) == generate_ipv6(faults=PCAP_FAULTS, seed=2)
    assert ipv6_hello_world("IP6.2") == ipv6_hello_world("IP6.2")


@pytest.mark.parametrize("requirement", load_requirements("ipv6"), ids=lambda r: r.id)
def test_hello_world_plants_one_fault_that_the_seeds_find(requirement) -> None:
    fmt, data, planted = ipv6_hello_world(requirement.id)
    assert fmt == ("csv" if requirement.id == "IP6.2" else "pcap")
    records = _records(fmt, data)
    assert 10 <= len(records) <= 15
    assert isinstance(planted, list) and len(planted) == 1
    assert planted[0] == PlantedFault(
        fault=requirement.hello_world, requirement=requirement.id, packets=planted[0].packets
    )
    assert len(planted[0].packets) == 1
    rows = score(evaluate(IPV6_SEEDS, records, "ipv6"), IPV6_SEEDS, planted)
    assert [(r.requirement, r.planted, r.detected, r.false_alarms, r.recall) for r in rows] == [
        (requirement.id, 1, 1, 0, 1.0)
    ]


def test_field_overflow_hello_world_row() -> None:
    _, data, planted = ipv6_hello_world("IP6.2")
    records = ipv6_csv_records(data)[0]
    row = records[planted[0].packets[0]]
    assert (row["hop_limit"], row["flow_label"]) == (300, 1048576)
    assert len(records) == 12


def test_unknown_hello_world_raises() -> None:
    with pytest.raises(ValueError):
        ipv6_hello_world("UC1.1")


def test_notebook_example_round_trips_to_the_demo_labels() -> None:
    records, labels = ipv6_csv_records(notebook_example())
    demo_records, demo_labels = ipv6_csv_records(Path(__file__).with_name("notebook_demo.csv").read_bytes())
    assert labels == demo_labels
    assert labels.noncompliant == [1, 2, 3, 6, 8]
    assert labels.labeled == [0, 1, 2, 3, 5, 6, 8]
    assert records == demo_records


def test_seed_rules_on_the_notebook_example() -> None:
    records, labels = ipv6_csv_records(notebook_example())
    verdicts = {v.rule_id: v for v in evaluate(IPV6_SEEDS, records, "ipv6")}
    assert verdicts["SEED6-VERSION"].packets == [1]
    assert verdicts["SEED6-HOP-LIMIT"].packets == [2]
    assert (verdicts["SEED6-HOP-LIMIT"].not_evaluated, verdicts["SEED6-HOP-LIMIT"].outcome) == (1, "fail")
    assert verdicts["SEED6-SRC-NOT-MULTICAST"].packets == [3]
    assert verdicts["SEED6-FLOW-LABEL"].packets == [6]
    assert verdicts["SEED6-PAYLOAD-LENGTH"].packets == [7, 8]
    assert verdicts["SEED6-PAYLOAD-LENGTH"].not_evaluated == 1
    failing = {p for v in verdicts.values() for p in v.packets}
    assert failing & set(labels.labeled) == set(labels.noncompliant)
    assert 7 not in labels.labeled
