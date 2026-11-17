"""Tests for the protocol sections that the packet grid and the packet inspector show."""

import pytest

from janett_ai.core.generate import hello_world
from janett_ai.core.ipv6.generate import notebook_example
from janett_ai.core.ipv6.packets import Ipv6Packet, udp_segment, write_ipv6_pcap
from janett_ai.core.records import fields_for
from janett_ai.core.sections import GRID_SECTIONS, packet_sections

_HOP_BY_HOP = 0
_UDP = 17


def _by_key(sections):
    return {s.key: s for s in sections}


def _hex_bytes(text: str) -> int:
    return len(text.split())


def _dis_hello_world() -> bytes:
    return hello_world("UC1.4")[1]


def test_dis_packet_reads_as_capture_header_and_body():
    sections = packet_sections("dis", "pcap", _dis_hello_world(), 0)
    assert [s.key for s in sections] == ["capture", "header", "body"]
    by_key = _by_key(sections)
    assert _hex_bytes(by_key["header"].hex) == 12
    header = {f.name: f for f in by_key["header"].fields}
    assert header["pdu_type"].value == "Entity State (1)"
    assert header["pdu_type"].raw == 1
    labels = {f.label for f in by_key["body"].fields}
    assert {"Entity type", "Marking", "Location", "Orientation", "Velocity"} <= labels
    assert by_key["body"].hex and by_key["capture"].hex is None


def test_hex_is_sixteen_byte_pairs_per_line():
    body = _by_key(packet_sections("dis", "pcap", _dis_hello_world(), 0))["body"]
    lines = body.hex.splitlines()
    assert all(len(line.split()) == 16 for line in lines[:-1])
    assert all(len(pair) == 2 and pair == pair.lower() for line in lines for pair in line.split())


def test_dis_body_that_is_not_entity_state_says_it_is_not_decoded():
    data = bytearray(_dis_hello_world())
    # Byte 2 of the PDU header is the PDU type: 24 + 16 (record) + 42 (Ethernet, IPv4, UDP) + 2.
    data[24 + 16 + 42 + 2] = 2
    body = _by_key(packet_sections("dis", "pcap", bytes(data), 0))["body"]
    assert "Body not decoded for this PDU type." in [f.value for f in body.fields]


def _ipv6_with_hop_by_hop() -> bytes:
    hop_by_hop = bytes([_UDP, 0]) + bytes(6)  # next header UDP, length 0 (8 bytes), padding
    packet = Ipv6Packet(
        ts_ns=1_700_000_000_000_000_000,
        src="2001:db8::1",
        dst="2001:db8::2",
        next_header=_HOP_BY_HOP,
        payload=hop_by_hop + udp_segment(5000, 6000, b"hello"),
    )
    return write_ipv6_pcap([packet])


def test_ipv6_packet_lists_each_extension_header():
    sections = packet_sections("ipv6", "pcap", _ipv6_with_hop_by_hop(), 0)
    assert [s.key for s in sections] == ["capture", "header", "extensions", "upper", "derived"]
    by_key = _by_key(sections)
    chain = [f for f in by_key["extensions"].fields if f.name.startswith("extension_")]
    assert [f.value for f in chain] == ["Hop-by-hop options (0), 8 bytes"]
    assert _hex_bytes(by_key["extensions"].hex) == 8
    upper = {f.name: f for f in by_key["upper"].fields}
    assert upper["upper_protocol"].value == "UDP (17)"
    header = {f.name: f for f in by_key["header"].fields}
    assert header["src"].value == "2001:db8::1"
    assert _hex_bytes(by_key["header"].hex) == 40
    assert by_key["derived"].hex is None


def test_csv_rows_have_no_bytes():
    sections = packet_sections("ipv6", "csv", notebook_example(), 0)
    assert [s.key for s in sections] == ["capture", "header", "extensions", "upper", "derived"]
    assert all(s.hex is None for s in sections)


@pytest.mark.parametrize(("protocol", "fmt", "data"), [("dis", "pcap", _dis_hello_world()), ("ipv6", "csv", None)])
def test_an_index_past_the_end_raises(protocol, fmt, data):
    with pytest.raises(IndexError):
        packet_sections(protocol, fmt, data if data is not None else notebook_example(), 999)


@pytest.mark.parametrize("protocol", ["dis", "ipv6"])
def test_grid_sections_cover_every_field_exactly_once(protocol):
    names = [name for _, _, fields in GRID_SECTIONS[protocol] for name in fields]
    assert sorted(names) == sorted(fields_for(protocol))
    assert len(names) == len(set(names))


def test_grid_sections_keep_the_display_order():
    assert [key for key, _, _ in GRID_SECTIONS["dis"]] == ["capture", "header", "body"]
    assert [key for key, _, _ in GRID_SECTIONS["ipv6"]] == ["capture", "header", "extensions", "upper", "derived"]


def test_core_never_imports_the_ui():
    from pathlib import Path

    import janett_ai.core

    core = Path(janett_ai.core.__file__).parent
    offenders = [str(f.relative_to(core)) for f in core.rglob("*.py") if "janett_ai.ui" in f.read_text()]
    assert offenders == []


def test_section_labels_match_the_grid_labels():
    from janett_ai.ui import narrate

    header = _by_key(packet_sections("dis", "pcap", _dis_hello_world(), 0))["header"]
    assert {f.name: f.label for f in header.fields}["length"] == narrate.FIELD_LABELS["length"]
