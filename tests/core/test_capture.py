"""Tests for classic pcap reading and writing."""

import struct

import pytest

from janett_ai.core.capture import Capture, Datagram, PcapError, read_pcap, write_pcap


def _global_header(linktype: int = 1, magic: bytes = b"\x4d\x3c\xb2\xa1", order: str = "<") -> bytes:
    return magic + struct.pack(order + "HHiIII", 2, 4, 0, 0, 65535, linktype)


def _record(frame: bytes, ts_sec: int = 1, ts_frac: int = 2, order: str = "<") -> bytes:
    return struct.pack(order + "IIII", ts_sec, ts_frac, len(frame), len(frame)) + frame


def _datagrams() -> list[Datagram]:
    return [
        Datagram(0, 1_700_000_000_123_456_789, "10.0.0.1:3000", "239.1.2.3:3000", b"\x07\x01\x01\x01"),
        Datagram(1, 1_700_000_001_000_000_000, "10.0.0.2:3001", "10.0.0.9:3000", b""),
        Datagram(2, 1_700_000_002_000_000_001, "192.168.1.5:65535", "255.255.255.255:1", b"x" * 100),
    ]


def test_round_trip() -> None:
    datagrams = _datagrams()
    assert read_pcap(write_pcap(datagrams)) == Capture(datagrams, 0)


def test_skips_non_udp() -> None:
    arp = b"\xff" * 6 + b"\x02" * 6 + b"\x08\x06" + b"\x00" * 28
    udp = write_pcap([Datagram(0, 5, "1.2.3.4:5", "6.7.8.9:10", b"hi")])[24 + 16 :]
    data = _global_header() + _record(arp) + _record(udp)
    capture = read_pcap(data)
    assert capture.skipped_frames == 1
    assert [d.payload for d in capture.datagrams] == [b"hi"]
    assert capture.datagrams[0].index == 0


def test_pcapng_rejected() -> None:
    with pytest.raises(PcapError, match="pcapng"):
        read_pcap(b"\x0a\x0d\x0d\x0a" + b"\x00" * 40)


def test_linktype_rejected() -> None:
    with pytest.raises(PcapError, match="link type 113"):
        read_pcap(_global_header(linktype=113))


def test_not_a_pcap() -> None:
    with pytest.raises(PcapError, match="not a pcap file"):
        read_pcap(b"hello world" * 5)


def test_truncated_record() -> None:
    data = _global_header() + struct.pack("<IIII", 1, 2, 500, 500) + b"\x00" * 10
    with pytest.raises(PcapError, match="truncated"):
        read_pcap(data)


def test_microsecond_big_endian_vlan_and_padding() -> None:
    ip_payload = b"abc"
    udp = struct.pack(">HHHH", 1111, 2222, 8 + len(ip_payload), 0) + ip_payload
    ip = struct.pack(">BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 0, 0, 64, 17, 0, bytes([1, 1, 1, 1]), bytes([2, 2, 2, 2]))
    frame = b"\x00" * 12 + b"\x81\x00" + b"\x00\x05" + b"\x08\x00" + ip + udp + b"\x00" * 7
    data = _global_header(magic=b"\xa1\xb2\xc3\xd4", order=">") + _record(frame, 10, 7, ">")
    (datagram,) = read_pcap(data).datagrams
    assert datagram == Datagram(0, 10_000_007_000, "1.1.1.1:1111", "2.2.2.2:2222", b"abc")


def test_fragment_counts_as_skipped() -> None:
    udp = write_pcap([Datagram(0, 0, "1.1.1.1:1", "2.2.2.2:2", b"abc")])[24 + 16 :]
    frag = bytearray(udp)
    frag[14 + 6 : 14 + 8] = struct.pack(">H", 1)  # nonzero fragment offset
    capture = read_pcap(_global_header() + _record(bytes(frag)))
    assert capture == Capture([], 1)


def test_written_ipv4_checksum_is_valid() -> None:
    frame = write_pcap([Datagram(0, 0, "10.0.0.1:1", "10.0.0.2:2", b"abc")])[24 + 16 :]
    total = sum(struct.unpack(">10H", frame[14:34]))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    assert total == 0xFFFF


def test_parse_dis_ports() -> None:
    from janett_ai.core.capture import DEFAULT_DIS_PORTS, parse_dis_ports

    assert DEFAULT_DIS_PORTS == frozenset({3000})
    assert parse_dis_ports("3000") == frozenset({3000})
    assert parse_dis_ports(" 3000, 3001 ,") == frozenset({3000, 3001})
    for bad in ("", "abc", "0", "70000"):
        with pytest.raises(ValueError):
            parse_dis_ports(bad)


def test_is_dis_matches_either_port() -> None:
    from janett_ai.core.capture import is_dis

    assert is_dis(Datagram(0, 0, "10.0.0.1:3000", "239.1.2.3:3000", b""))
    assert is_dis(Datagram(0, 0, "10.0.0.1:50000", "10.0.0.2:3000", b""))
    assert is_dis(Datagram(0, 0, "10.0.0.1:3000", "10.0.0.2:50000", b""))
    assert not is_dis(Datagram(0, 0, "10.0.0.1:5353", "224.0.0.251:5353", b""))
    assert is_dis(Datagram(0, 0, "10.0.0.1:4000", "10.0.0.2:4000", b""), frozenset({4000}))
