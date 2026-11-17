"""Generate IPv6 demo captures with planted violations, and the IPv6 hello worlds.

The planted violations are the ground truth that `score` compares rule verdicts with.
"""

from __future__ import annotations

import csv
import io
import random

from janett_ai.core.generate import BASE_TS_NS, PlantedFault
from janett_ai.core.ipv6.csv_import import Labels
from janett_ai.core.ipv6.packets import Ipv6Packet, icmpv6_message, tcp_segment, udp_segment, write_ipv6_pcap
from janett_ai.core.requirements import load_requirements

IPV6_FAULTS: dict[str, str] = {
    "version_not_6": "IP6.1",
    "field_overflow": "IP6.2",
    "multicast_source": "IP6.3",
    "payload_length_mismatch": "IP6.4",
    "next_header_mismatch": "IP6.5",
}

_TCP, _UDP, _ICMPV6 = 6, 17, 58
_DESTINATION = "2001:db8::100"
_SOURCES = [f"2001:db8::{n}" for n in range(1, 5)]
_MULTICAST_SOURCE = "ff02::1"
_ICMPV6_ECHO_REQUEST = 128
_BAD_VERSION = 4
_LENGTH_ERROR = 4
_HELLO_PACKETS = 12
_HELLO_SEED = 1
_OVERFLOW_HOP_LIMIT = 300
_OVERFLOW_FLOW_LABEL = 1 << 20
_CSV_BASE_TS = 1_700_000_000


def _baseline(index: int) -> Ipv6Packet:
    """Packet `index` of the clean traffic: UDP, TCP, and ICMPv6 in turn."""
    kind = (_UDP, _TCP, _ICMPV6)[index % 3]
    if kind == _UDP:
        payload = udp_segment(4000, 5000, bytes(8))
    elif kind == _TCP:
        payload = tcp_segment(4000, 5000)
    else:
        payload = icmpv6_message(_ICMPV6_ECHO_REQUEST, 0, bytes(12))
    return Ipv6Packet(
        ts_ns=BASE_TS_NS + index * 1_000_000_000,
        src=_SOURCES[index % len(_SOURCES)],
        dst=_DESTINATION,
        next_header=kind,
        payload=payload,
        flow_label=1,
        hop_limit=64,
    )


def _plant(fault: str, packet: Ipv6Packet) -> Ipv6Packet:
    match fault:
        case "version_not_6":
            return _replace(packet, version=_BAD_VERSION)
        case "multicast_source":
            return _replace(packet, src=_MULTICAST_SOURCE)
        case "payload_length_mismatch":
            return _replace(packet, payload_length=len(packet.payload) + _LENGTH_ERROR)
        case _:  # next_header_mismatch: a UDP payload that the header calls TCP
            return _replace(packet, next_header=_TCP)


def _replace(packet: Ipv6Packet, **changes) -> Ipv6Packet:
    return Ipv6Packet(**{**packet.__dict__, **changes})


def generate_ipv6(
    packets: int = 12, faults: list[str] | None = None, seed: int = 0
) -> tuple[bytes, list[PlantedFault]]:
    """Builds a pcap of IPv6 traffic with the faults in `faults` planted.

    The traffic cycles UDP, TCP, and ICMPv6 between `2001:db8::1` to `::4` and
    `2001:db8::100`. Each fault lands on its own packet, chosen by `seed`.

    Returns the pcap bytes and the ground truth, one `PlantedFault` per fault.

    Raises:
        ValueError: If a fault is unknown, is `field_overflow`, which only a CSV can
            carry, or finds no free packet to land on.
    """
    faults = faults or []
    for fault in faults:
        if fault == "field_overflow":
            raise ValueError(
                "field_overflow can't be written to a pcap, because a field's width can't overflow; use a CSV"
            )
        if fault not in IPV6_FAULTS:
            raise ValueError(f"unknown fault {fault!r}; valid faults are {sorted(IPV6_FAULTS)}")
    rng = random.Random(seed)
    built = [_baseline(i) for i in range(packets)]
    taken: set[int] = set()
    planted: list[PlantedFault] = []
    for fault in faults:
        eligible = [
            i
            for i in range(packets)
            if i not in taken and (fault != "next_header_mismatch" or built[i].next_header == _UDP)
        ]
        if not eligible:
            raise ValueError(f"fault {fault!r} has no free packet in {packets} packets")
        chosen = rng.choice(eligible)
        taken.add(chosen)
        built[chosen] = _plant(fault, built[chosen])
        planted.append(PlantedFault(fault=fault, requirement=IPV6_FAULTS[fault], packets=[chosen]))
    return write_ipv6_pcap(built), planted


_CSV_COLUMNS = [
    "version",
    "traffic_class",
    "flow_label",
    "payload_length",
    "next_header",
    "hop_limit",
    "src",
    "dst",
    "src_port",
    "dst_port",
    "upper_protocol",
    "captured_ipv6_payload_length",
    "capture_complete",
    "timestamp",
]


def _csv_row(index: int, **changes) -> dict:
    """A clean row of the notebook's CSV format, the way `_baseline` builds a packet."""
    kind = (_UDP, _TCP, _ICMPV6)[index % 3]
    row = {
        "version": 6,
        "traffic_class": 0,
        "flow_label": 1,
        "payload_length": 16,
        "next_header": kind,
        "hop_limit": 64,
        "src": "2001:db8::1",
        "dst": "2001:db8::2",
        "src_port": None if kind == _ICMPV6 else 4000,
        "dst_port": None if kind == _ICMPV6 else 5000,
        "upper_protocol": kind,
        "captured_ipv6_payload_length": 16,
        "capture_complete": True,
        "timestamp": _CSV_BASE_TS + index,
    }
    return {**row, **changes}


def _csv_bytes(rows: list[dict], label_column: bool = False) -> bytes:
    columns = [*_CSV_COLUMNS, "Compliance_Truth"] if label_column else _CSV_COLUMNS
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: "" if v is None else v for k, v in row.items()})
    return out.getvalue().encode()


def ipv6_hello_world(requirement_id: str) -> tuple[str, bytes, list[PlantedFault] | Labels]:
    """Builds the smallest capture that plants the fault for `requirement_id`.

    Returns the format, `"pcap"` or `"csv"`, the file bytes, and the ground truth.
    IP6.2 is a 12-row CSV, because a field's width can't overflow on the wire. The
    other use cases are 12-packet pcaps. Both have a fixed seed.

    Raises:
        ValueError: If the requirement isn't an IPv6 requirement or has no hello world.
    """
    by_id = {r.id: r for r in load_requirements("ipv6")}
    if requirement_id not in by_id:
        raise ValueError(f"unknown IPv6 requirement {requirement_id!r}")
    fault = by_id[requirement_id].hello_world
    if fault is None:
        raise ValueError(f"{requirement_id} has no hello world yet.")
    if fault != "field_overflow":
        data, planted = generate_ipv6(packets=_HELLO_PACKETS, faults=[fault], seed=_HELLO_SEED)
        return "pcap", data, planted
    chosen = random.Random(_HELLO_SEED).randrange(_HELLO_PACKETS)
    rows = [_csv_row(i) for i in range(_HELLO_PACKETS)]
    rows[chosen] = _csv_row(chosen, hop_limit=_OVERFLOW_HOP_LIMIT, flow_label=_OVERFLOW_FLOW_LABEL)
    planted = [PlantedFault(fault=fault, requirement=IPV6_FAULTS[fault], packets=[chosen])]
    return "csv", _csv_bytes(rows), planted


def notebook_example() -> bytes:
    """The notebook's `demo_packets()` as CSV bytes, with a `Compliance_Truth` column.

    Ground truth: 1 is compliant, 0 is noncompliant, and empty is unlabeled.
    """
    # Row k is the notebook's packet k. The cycle of UDP, TCP, and ICMPv6 matches the notebook's.
    rows = [
        _csv_row(0, Compliance_Truth=1),
        _csv_row(1, version=4, Compliance_Truth=0),
        _csv_row(2, hop_limit=300, Compliance_Truth=0),
        _csv_row(3, src="ff02::1", Compliance_Truth=0),
        _csv_row(4, hop_limit=None),
        _csv_row(5, hop_limit=0, Compliance_Truth=1),
        _csv_row(6, flow_label=_OVERFLOW_FLOW_LABEL, Compliance_Truth=0),
        _csv_row(7, payload_length=0),
        _csv_row(8, payload_length=20, Compliance_Truth=0),
        _csv_row(9, capture_complete=False),
    ]
    return _csv_bytes(rows, label_column=True)
