"""Read IPv6 packets from a pcap into records, and write IPv6 pcaps for the generator."""

from __future__ import annotations

import ipaddress
import struct
from dataclasses import dataclass

from janett_ai.core.capture import iter_frames

_ETHERTYPE_IPV6 = 0x86DD
_ETHERTYPE_VLAN = 0x8100
_BASE_HEADER_LENGTH = 40
_ETHERNET_HEADER_LENGTH = 14
_ETHERNET_MINIMUM_FRAME = 60  # without the 4-byte FCS; shorter frames are padded to this
_EXTENSION_HEADERS = frozenset({0, 43, 44, 60})  # hop-by-hop, routing, fragment, destination options
_FRAGMENT = 44
_TCP, _UDP, _ICMPV6 = 6, 17, 58
_ICMPV6_TYPES = frozenset(range(1, 5)) | frozenset(range(128, 144))

# Placeholder MAC addresses written into every frame.
_DST_MAC = b"\x02\x00\x00\x00\x00\x02"
_SRC_MAC = b"\x02\x00\x00\x00\x00\x01"


@dataclass(frozen=True)
class Ipv6Packet:
    """An IPv6 packet to write into a pcap.

    `payload` is everything after the 40-byte base header, extension headers
    included. `payload_length` is what the header declares, and defaults to
    `len(payload)`. `snap` keeps only that many payload bytes in the capture
    and leaves the frame's original length unchanged. The base header and
    Ethernet header are always kept.
    """

    ts_ns: int
    src: str
    dst: str
    next_header: int
    payload: bytes
    version: int = 6
    traffic_class: int = 0
    flow_label: int = 0
    hop_limit: int = 64
    payload_length: int | None = None
    snap: int | None = None


def udp_segment(src_port: int, dst_port: int, data: bytes = b"") -> bytes:
    """Build a UDP header, with a zero checksum, followed by `data`."""
    return struct.pack(">HHHH", src_port, dst_port, 8 + len(data), 0) + data


def tcp_segment(src_port: int, dst_port: int, data: bytes = b"") -> bytes:
    """Build a 20-byte TCP header, with a zero checksum, followed by `data`."""
    return struct.pack(">HHIIBBHHH", src_port, dst_port, 0, 0, 5 << 4, 0x02, 65535, 0, 0) + data


def icmpv6_message(icmp_type: int, code: int, body: bytes = b"") -> bytes:
    """Build an ICMPv6 header, with a zero checksum, followed by `body`."""
    return struct.pack(">BBH", icmp_type, code, 0) + body


def write_ipv6_pcap(packets: list[Ipv6Packet]) -> bytes:
    """Serialize packets as a little-endian, nanosecond-resolution Ethernet pcap file."""
    out = bytearray(b"\x4d\x3c\xb2\xa1" + struct.pack("<HHiIII", 2, 4, 0, 0, 65535, 1))
    for packet in packets:
        frame, original = _build_frame(packet)
        seconds, fraction = divmod(packet.ts_ns, 1_000_000_000)
        out += struct.pack("<IIII", seconds, fraction, len(frame), original) + frame
    return bytes(out)


def _build_frame(packet: Ipv6Packet) -> tuple[bytes, int]:
    declared = len(packet.payload) if packet.payload_length is None else packet.payload_length
    _check_width("version", packet.version, 4)
    _check_width("traffic_class", packet.traffic_class, 8)
    _check_width("flow_label", packet.flow_label, 20)
    _check_width("payload_length", declared, 16)
    _check_width("next_header", packet.next_header, 8)
    _check_width("hop_limit", packet.hop_limit, 8)
    first_word = (packet.version << 28) | (packet.traffic_class << 20) | packet.flow_label
    header = struct.pack(">IHBB", first_word, declared, packet.next_header, packet.hop_limit)
    header += ipaddress.IPv6Address(packet.src).packed + ipaddress.IPv6Address(packet.dst).packed
    prefix = _DST_MAC + _SRC_MAC + struct.pack(">H", _ETHERTYPE_IPV6) + header
    original = len(prefix) + len(packet.payload)
    kept = packet.payload if packet.snap is None else packet.payload[: packet.snap]
    return prefix + kept, original


def _check_width(name: str, value: int, bits: int) -> None:
    if not 0 <= value < 1 << bits:
        raise ValueError(f"{name} {value} does not fit in {bits} bits")


def ipv6_records(pcap: bytes) -> tuple[list[dict], int]:
    """Parse a classic pcap file into one record per IPv6 frame.

    A record has exactly the keys of `IPV6_FIELDS`. Frames whose ethertype isn't
    IPv6, or that end before the 40-byte base header, count toward the second
    value. Raises `PcapError` when the file isn't a readable classic pcap.
    """
    records: list[dict] = []
    other = 0
    for frame in iter_frames(pcap):
        parsed = _parse_frame(frame.data, len(records), frame.ts_ns, frame.orig_len)
        if parsed is None:
            other += 1
        else:
            records.append(parsed[0])
    return records, other


def ipv6_packet(pcap: bytes, index: int) -> tuple[dict, bytes]:
    """Return the record of the IPv6 packet at `index` and the packet's captured bytes.

    The bytes start at the base header and leave out Ethernet padding. `index` counts IPv6
    packets only, as record indexes do. Raises `IndexError` when there is no such packet and
    `PcapError` when the file isn't a readable classic pcap.
    """
    position = 0
    for frame in iter_frames(pcap):
        parsed = _parse_frame(frame.data, position, frame.ts_ns, frame.orig_len)
        if parsed is None:
            continue
        if position == index:
            return parsed
        position += 1
    raise IndexError(f"no IPv6 packet {index}")


def _parse_frame(frame: bytes, index: int, ts_ns: int, orig_len: int) -> tuple[dict, bytes] | None:
    """Return the record of an IPv6 frame and its bytes from the base header on, else `None`."""
    if len(frame) < _ETHERNET_HEADER_LENGTH:
        return None
    offset = 12
    ethertype = int.from_bytes(frame[offset : offset + 2], "big")
    if ethertype == _ETHERTYPE_VLAN:
        offset = 16
        ethertype = int.from_bytes(frame[offset : offset + 2], "big")
    packet = frame[offset + 2 :]
    if ethertype != _ETHERTYPE_IPV6 or len(packet) < _BASE_HEADER_LENGTH:
        return None
    first_word, payload_length, next_header, hop_limit = struct.unpack_from(">IHBB", packet)
    src = str(ipaddress.IPv6Address(packet[8:24]))
    dst = str(ipaddress.IPv6Address(packet[24:40]))
    payload = packet[_BASE_HEADER_LENGTH:]
    if len(frame) == _ETHERNET_MINIMUM_FRAME and len(payload) > payload_length:
        payload = payload[:payload_length]  # drop Ethernet padding
    final_next_header, transport, chain = walk_extension_headers(next_header, payload)
    complete = orig_len == len(frame)
    fragment_offset = _fragment_offset(payload, chain)
    later_fragment = fragment_offset not in (None, 0)
    # The bytes can't support a guess when the capture cut the packet, when they're one
    # fragment of a larger datagram, or when the extension chain ends early.
    guessable = complete and fragment_offset is None and final_next_header not in _EXTENSION_HEADERS
    record: dict = {
        "index": index,
        "ts_ns": ts_ns,
        "src": src,
        "dst": dst,
        "version": first_word >> 28,
        "traffic_class": (first_word >> 20) & 0xFF,
        "flow_label": first_word & 0xFFFFF,
        "payload_length": payload_length,
        "next_header": next_header,
        "hop_limit": hop_limit,
        "src_port": None,
        "dst_port": None,
        "final_next_header": final_next_header,
        "upper_protocol": _infer_upper_protocol(final_next_header, transport) if guessable else None,
        "captured_payload_length": len(payload) if complete else None,
        "capture_complete": int(complete),
        "icmp_type": None,
        "icmp_code": None,
        "src_is_multicast": int(ipaddress.IPv6Address(src).is_multicast),
        "dst_is_multicast": int(ipaddress.IPv6Address(dst).is_multicast),
    }
    if later_fragment:
        pass  # a later fragment starts mid-payload, so it holds no ports or ICMPv6 type
    elif final_next_header in (_TCP, _UDP) and len(transport) >= 4:
        record["src_port"], record["dst_port"] = struct.unpack_from(">HH", transport)
    elif final_next_header == _ICMPV6 and len(transport) >= 2:
        record["icmp_type"], record["icmp_code"] = transport[0], transport[1]
    return record, packet[:_BASE_HEADER_LENGTH] + payload


def walk_extension_headers(next_header: int, payload: bytes) -> tuple[int, bytes, list[tuple[int, int]]]:
    """Walk the extension headers at the start of `payload`.

    Return the next-header value after the extension headers, the bytes from there on, and
    `(header type, length in bytes)` for each extension header in the chain. Stops at the last
    header it can read when the payload ends inside the chain.
    """
    offset = 0
    chain: list[tuple[int, int]] = []
    while next_header in _EXTENSION_HEADERS and len(payload) >= offset + 2:
        length = 8 if next_header == _FRAGMENT else (payload[offset + 1] + 1) * 8
        if len(payload) < offset + length:
            break
        chain.append((next_header, length))
        next_header = payload[offset]
        offset += length
    return next_header, payload[offset:], chain


def _fragment_offset(payload: bytes, chain: list[tuple[int, int]]) -> int | None:
    """Return the fragment offset in bytes, or `None` for a packet that isn't a fragment.

    An atomic fragment (offset 0, no more fragments) holds the whole datagram, so it counts
    as no fragment. The first fragment of several returns 0.
    """
    offset = 0
    for header, length in chain:
        if header == _FRAGMENT:
            word = int.from_bytes(payload[offset + 2 : offset + 4], "big")
            fragment_offset, more = word & 0xFFF8, word & 1
            return None if (fragment_offset, more) == (0, 0) else fragment_offset
        offset += length
    return None


def _looks_like_udp(transport: bytes) -> bool:
    return len(transport) >= 8 and int.from_bytes(transport[4:6], "big") == len(transport)


def _looks_like_tcp(transport: bytes) -> bool:
    if len(transport) < 20:
        return False
    data_offset = transport[12] >> 4
    return 5 <= data_offset <= 15 and len(transport) >= data_offset * 4


def _looks_like_icmpv6(transport: bytes) -> bool:
    return len(transport) >= 4 and transport[0] in _ICMPV6_TYPES


_SHAPES = {_UDP: _looks_like_udp, _TCP: _looks_like_tcp, _ICMPV6: _looks_like_icmpv6}


def _infer_upper_protocol(claimed: int, transport: bytes) -> int | None:
    """Infer the upper-layer protocol from the bytes of a whole, unfragmented transport header.

    The claimed protocol wins when its bytes fit it. The first byte of a TCP or UDP header
    is the high byte of a port, so checking another shape first would mistake ordinary
    traffic for ICMPv6. Other shapes are tried, strictest first, only when the claim doesn't fit.
    A claim of a protocol with no known shape, such as OSPFv3 or ESP, can't be checked, so the
    result is None and the packet counts as not evaluated.
    """
    if claimed not in _SHAPES:
        return None
    if _SHAPES[claimed](transport):
        return claimed
    for protocol, fits in _SHAPES.items():
        if protocol != claimed and fits(transport):
            return protocol
    return None
