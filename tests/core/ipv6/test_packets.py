"""Tests for IPv6 pcap reading and writing."""

import struct

from janett_ai.core.capture import read_pcap
from janett_ai.core.generate import Scenario, generate
from janett_ai.core.ipv6.fields import IPV6_FIELDS
from janett_ai.core.ipv6.packets import (
    Ipv6Packet,
    icmpv6_message,
    ipv6_records,
    tcp_segment,
    udp_segment,
    write_ipv6_pcap,
)
from janett_ai.core.rules.evaluate import evaluate
from janett_ai.core.rules.model import load_seed_rules

TS = 1_700_000_000_123_456_789
SRC = "2001:db8::1"
DST = "2001:db8::2"


def _packet(next_header: int, payload: bytes, **kwargs) -> Ipv6Packet:
    return Ipv6Packet(ts_ns=TS, src=kwargs.pop("src", SRC), dst=DST, next_header=next_header, payload=payload, **kwargs)


def _one(packet: Ipv6Packet) -> dict:
    records, other = ipv6_records(write_ipv6_pcap([packet]))
    assert other == 0
    return records[0]


def test_round_trip_udp_tcp_icmpv6() -> None:
    packets = [
        _packet(17, udp_segment(4000, 5000, b"x" * 8), traffic_class=0xB8, flow_label=0x12345, hop_limit=64),
        _packet(6, tcp_segment(4001, 80, b"y" * 4)),
        _packet(58, icmpv6_message(128, 0, b"z" * 4)),
    ]
    records, other = ipv6_records(write_ipv6_pcap(packets))
    assert other == 0
    assert [set(r) for r in records] == [set(IPV6_FIELDS)] * 3
    udp, tcp, icmp = records
    assert (udp["index"], udp["ts_ns"], udp["src"], udp["dst"]) == (0, TS, SRC, DST)
    assert (udp["version"], udp["traffic_class"], udp["flow_label"], udp["hop_limit"]) == (6, 0xB8, 0x12345, 64)
    assert (udp["payload_length"], udp["next_header"], udp["final_next_header"]) == (16, 17, 17)
    assert (udp["src_port"], udp["dst_port"], udp["upper_protocol"]) == (4000, 5000, 17)
    assert (udp["icmp_type"], udp["icmp_code"]) == (None, None)
    assert (udp["capture_complete"], udp["captured_payload_length"]) == (1, 16)
    assert (tcp["src_port"], tcp["dst_port"], tcp["upper_protocol"]) == (4001, 80, 6)
    assert (icmp["src_port"], icmp["dst_port"], icmp["upper_protocol"]) == (None, None, 58)
    assert (icmp["icmp_type"], icmp["icmp_code"]) == (128, 0)
    assert (udp["src_is_multicast"], udp["dst_is_multicast"]) == (0, 0)


def test_extension_headers_set_final_next_header() -> None:
    hop_by_hop = bytes([17, 0]) + b"\x01\x04\x00\x00\x00\x00"  # next header 17, 8 bytes
    record = _one(_packet(0, hop_by_hop + udp_segment(4000, 5000, b"abcd")))
    assert (record["next_header"], record["final_next_header"]) == (0, 17)
    assert (record["src_port"], record["dst_port"], record["upper_protocol"]) == (4000, 5000, 17)


def test_routing_destination_and_fragment_headers_are_walked() -> None:
    routing = bytes([60, 0]) + b"\x00" * 6  # next header 60, 8 bytes
    destination = bytes([44, 1]) + b"\x00" * 14  # next header 44, 16 bytes
    fragment = bytes([17, 0]) + b"\x00" * 6  # next header 17, always 8 bytes
    payload = routing + destination + fragment + udp_segment(4000, 5000, b"abcd")
    record = _one(_packet(43, payload))
    assert (record["next_header"], record["final_next_header"]) == (43, 17)
    assert (record["src_port"], record["dst_port"]) == (4000, 5000)


def test_snap_marks_capture_incomplete() -> None:
    record = _one(_packet(17, udp_segment(4000, 5000, b"x" * 40), snap=20))
    assert record["capture_complete"] == 0
    assert record["captured_payload_length"] is None
    assert record["payload_length"] == 48


def test_multicast_source() -> None:
    record = _one(_packet(17, udp_segment(4000, 5000, b""), src="ff02::1"))
    assert record["src_is_multicast"] == 1


def test_version_nibble_is_kept_even_when_not_six() -> None:
    assert _one(_packet(17, udp_segment(4000, 5000, b""), version=4))["version"] == 4


def test_declared_length_can_disagree_with_the_payload() -> None:
    record = _one(_packet(17, udp_segment(4000, 5000, b"abcd"), payload_length=20))
    assert (record["payload_length"], record["captured_payload_length"]) == (20, 12)


def test_upper_protocol_is_inferred_from_the_payload() -> None:
    mismatch = _one(_packet(6, udp_segment(4000, 5000, b"abcd")))
    assert mismatch["final_next_header"] == 6
    assert mismatch["upper_protocol"] == 17
    unknown = _one(_packet(59, b"\x00" * 4))
    assert unknown["upper_protocol"] is None


def test_a_protocol_with_no_known_shape_is_not_evaluated_for_next_header() -> None:
    # An OSPFv3 hello and an ESP packet: their bytes can look like UDP or ICMPv6 by chance.
    ospf = struct.pack(">BBHIIHBB", 3, 1, 36, 0x0A000001, 0, 0xBEEF, 0, 0) + bytes(range(20))
    esp = bytes(range(60))
    (rule,) = [r for r in load_seed_rules() if r.id == "SEED6-NEXT-HEADER"]
    for next_header, payload in ((89, ospf), (50, esp)):
        record = _one(_packet(next_header, payload))
        assert record["upper_protocol"] is None
        (verdict,) = evaluate([rule], [record], "ipv6")
        assert verdict.outcome == "not_evaluated"


def test_ipv4_frames_are_counted_not_recorded() -> None:
    pcap, _ = generate(Scenario())
    frames = len(read_pcap(pcap).datagrams)
    assert ipv6_records(pcap) == ([], frames)


def test_vlan_tagged_frame_is_read() -> None:
    pcap = write_ipv6_pcap([_packet(17, udp_segment(4000, 5000, b"abcd"))])
    header, record = pcap[:24], pcap[24:]
    frame = record[16:]
    tagged = frame[:12] + struct.pack(">HH", 0x8100, 5) + frame[12:]
    ts_sec, ts_frac, _, _ = struct.unpack("<IIII", record[:16])
    pcap = header + struct.pack("<IIII", ts_sec, ts_frac, len(tagged), len(tagged)) + tagged
    records, other = ipv6_records(pcap)
    assert (len(records), other) == (1, 0)
    assert records[0]["src"] == SRC


def _padded(extra: int) -> dict:
    """A frame with a 2-byte payload that declares 2 bytes and carries `extra` more."""
    return _one(_packet(59, b"ab" + b"\x00" * extra, payload_length=2))


def test_ethernet_padding_is_not_counted_in_the_captured_payload() -> None:
    record = _padded(4)  # 14 + 40 + 6 = 60 bytes, the Ethernet minimum
    assert (record["payload_length"], record["captured_payload_length"]) == (2, 2)
    (rule,) = [r for r in load_seed_rules() if r.id == "SEED6-PAYLOAD-LENGTH"]
    (verdict,) = evaluate([rule], [record], "ipv6")
    assert verdict.outcome == "pass"


def test_extra_bytes_in_a_longer_frame_still_fail_ip6_4() -> None:
    record = _padded(5)  # 61 bytes is above the minimum, so the extra bytes are not padding
    assert record["captured_payload_length"] == 7
    (rule,) = [r for r in load_seed_rules() if r.id == "SEED6-PAYLOAD-LENGTH"]
    (verdict,) = evaluate([rule], [record], "ipv6")
    assert verdict.outcome == "fail"


def _next_header_verdict(packets: list[Ipv6Packet]):
    records, _ = ipv6_records(write_ipv6_pcap(packets))
    (rule,) = [r for r in load_seed_rules() if r.id == "SEED6-NEXT-HEADER"]
    (verdict,) = evaluate([rule], records, "ipv6")
    return records, verdict


def test_tcp_from_ports_whose_high_byte_is_an_icmpv6_type_passes_ip6_5() -> None:
    # 443 is 0x01BB and 33000 is 0x80E8; 0x01 and 0x80 are ICMPv6 types.
    records, verdict = _next_header_verdict(
        [_packet(6, tcp_segment(443, 51000, b"hello")), _packet(6, tcp_segment(33000, 443))]
    )
    assert [r["upper_protocol"] for r in records] == [6, 6]
    assert (verdict.outcome, verdict.failed, verdict.checked) == ("pass", 0, 2)


def test_truncated_udp_is_not_evaluated_for_ip6_5() -> None:
    records, verdict = _next_header_verdict([_packet(17, udp_segment(4000, 5000, b"x" * 40), snap=20)])
    assert records[0]["upper_protocol"] is None
    assert (verdict.outcome, verdict.failed, verdict.not_evaluated) == ("not_evaluated", 0, 1)


def _fragment(next_header: int, offset_bytes: int, more: bool) -> bytes:
    return bytes([next_header, 0]) + struct.pack(">HI", offset_bytes | int(more), 7)


def test_fragments_are_not_evaluated_for_ip6_5() -> None:
    first = _packet(44, _fragment(17, 0, more=True) + udp_segment(4000, 5000, b"x" * 40)[:24])
    later = _packet(44, _fragment(17, 24, more=False) + b"\x80" + b"y" * 23)  # starts mid-payload
    records, verdict = _next_header_verdict([first, later])
    assert [r["final_next_header"] for r in records] == [17, 17]
    assert [r["upper_protocol"] for r in records] == [None, None]
    assert (records[0]["src_port"], records[0]["dst_port"]) == (4000, 5000)  # the first fragment holds them
    assert (records[1]["src_port"], records[1]["dst_port"]) == (None, None)
    assert (verdict.outcome, verdict.failed, verdict.not_evaluated) == ("not_evaluated", 0, 2)


def test_an_atomic_fragment_is_still_inferred() -> None:
    record = _one(_packet(44, _fragment(17, 0, more=False) + udp_segment(4000, 5000, b"abcd")))
    assert record["upper_protocol"] == 17


def test_a_mismatched_header_still_fails_ip6_5() -> None:
    _, verdict = _next_header_verdict([_packet(6, udp_segment(4000, 5000, b"abcd"))])
    assert (verdict.outcome, verdict.failed) == ("fail", 1)
