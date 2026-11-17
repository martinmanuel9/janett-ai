"""Read and write classic pcap captures.

`iter_frames` yields every Ethernet frame, which the IPv6 reader uses. `read_pcap` and `write_pcap` handle the
IPv4 UDP datagrams that DIS travels in.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

_LINKTYPE_ETHERNET = 1
_ETHERTYPE_IPV4 = 0x0800
_ETHERTYPE_VLAN = 0x8100
_PROTOCOL_UDP = 17
_PCAPNG_MAGIC = b"\x0a\x0d\x0d\x0a"
_GLOBAL_HEADER_LENGTH = 24
_RECORD_HEADER_LENGTH = 16

# Maps the magic number, as read in file order, to (byte order, nanosecond resolution).
_MAGICS = {
    b"\xd4\xc3\xb2\xa1": ("<", False),
    b"\xa1\xb2\xc3\xd4": (">", False),
    b"\x4d\x3c\xb2\xa1": ("<", True),
    b"\xa1\xb2\x3c\x4d": (">", True),
}

# UDP port that DIS traffic uses unless the deployment configures others.
DEFAULT_DIS_PORTS: frozenset[int] = frozenset({3000})

# Placeholder MAC addresses written into every frame.
_DST_MAC = b"\x02\x00\x00\x00\x00\x02"
_SRC_MAC = b"\x02\x00\x00\x00\x00\x01"


class PcapError(ValueError):
    """The file isn't a classic pcap file this reader accepts."""


@dataclass(frozen=True)
class Datagram:
    """One UDP datagram. `src` and `dst` are `"ip:port"`; `ts_ns` is nanoseconds since the epoch."""

    index: int
    ts_ns: int
    src: str
    dst: str
    payload: bytes


@dataclass(frozen=True)
class Frame:
    """One captured Ethernet frame. `data` is the captured bytes and `orig_len` the length on the wire."""

    index: int
    ts_ns: int
    link_type: int
    data: bytes
    orig_len: int


@dataclass(frozen=True)
class Capture:
    """The UDP datagrams in a capture and the count of frames that weren't complete IPv4 UDP datagrams."""

    datagrams: list[Datagram]
    skipped_frames: int


def parse_dis_ports(text: str) -> frozenset[int]:
    """Parses a comma-separated list of UDP ports, such as `"3000,3001"`.

    Raises `ValueError` when the list is empty or holds anything but ports 1-65535.
    """
    ports = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit() or not 1 <= int(part) <= 65535:
            raise ValueError(f"not a UDP port: {part!r}")
        ports.add(int(part))
    if not ports:
        raise ValueError("the DIS port list is empty")
    return frozenset(ports)


def looks_like_pcap(data: bytes) -> bool:
    """Returns True when `data` starts with a classic pcap or pcapng magic number."""
    return data[:4] in _MAGICS or data[:4] == _PCAPNG_MAGIC


def is_dis(datagram: Datagram, ports: frozenset[int] = DEFAULT_DIS_PORTS) -> bool:
    """Returns True when the source port or the destination port of `datagram` is in `ports`.

    The check is by port only, never by header sanity, so a malformed DIS
    datagram still reaches the rules that flag it.
    """
    return _port(datagram.src) in ports or _port(datagram.dst) in ports


def _port(endpoint: str) -> int:
    return int(endpoint.rpartition(":")[2])


def iter_frames(data: bytes) -> Iterator[Frame]:
    """Yield the frames of a classic pcap file in file order.

    Raises `PcapError` for pcapng, a bad magic number, an unsupported link type,
    or a truncated record. The error surfaces when iteration reaches the problem.
    """
    data = bytes(data)
    if data[:4] == _PCAPNG_MAGIC:
        raise PcapError("pcapng is not supported; save as classic pcap")
    if len(data) < _GLOBAL_HEADER_LENGTH or data[:4] not in _MAGICS:
        raise PcapError("not a pcap file")
    byte_order, nanoseconds = _MAGICS[data[:4]]
    linktype = struct.unpack_from(byte_order + "I", data, 20)[0] & 0x0FFFFFFF
    if linktype != _LINKTYPE_ETHERNET:
        raise PcapError(f"link type {linktype} is not supported; expected Ethernet (1)")

    scale = 1 if nanoseconds else 1000
    header = struct.Struct(byte_order + "IIII")
    offset = _GLOBAL_HEADER_LENGTH
    index = 0
    while offset < len(data):
        if offset + _RECORD_HEADER_LENGTH > len(data):
            raise PcapError("truncated record header at end of file")
        seconds, fraction, captured, original = header.unpack_from(data, offset)
        start = offset + _RECORD_HEADER_LENGTH
        if start + captured > len(data):
            raise PcapError(f"truncated record: header claims {captured} bytes, {len(data) - start} remain")
        offset = start + captured
        yield Frame(index, seconds * 1_000_000_000 + fraction * scale, linktype, data[start:offset], original)
        index += 1


def read_pcap(data: bytes) -> Capture:
    """Parse a classic pcap file into its IPv4 UDP datagrams.

    Frames that aren't IPv4 UDP, and IPv4 fragments, count toward `skipped_frames`.
    Raises `PcapError` for pcapng, a bad magic number, an unsupported link type,
    or a truncated record.
    """
    datagrams: list[Datagram] = []
    skipped = 0
    for frame in iter_frames(data):
        parsed = _parse_frame(frame.data)
        if parsed is None:
            skipped += 1
            continue
        src, dst, payload = parsed
        datagrams.append(Datagram(len(datagrams), frame.ts_ns, src, dst, payload))
    return Capture(datagrams, skipped)


def _parse_frame(frame: bytes) -> tuple[str, str, bytes] | None:
    """Return (src, dst, payload) for a complete IPv4 UDP frame, else `None`."""
    if len(frame) < 14:
        return None
    offset = 12
    ethertype = int.from_bytes(frame[offset : offset + 2], "big")
    if ethertype == _ETHERTYPE_VLAN:
        if len(frame) < 18:
            return None
        offset = 16
        ethertype = int.from_bytes(frame[offset : offset + 2], "big")
    if ethertype != _ETHERTYPE_IPV4:
        return None
    ip = frame[offset + 2 :]
    if len(ip) < 20 or ip[0] >> 4 != 4:
        return None
    header_length = (ip[0] & 0x0F) * 4
    flags_offset = int.from_bytes(ip[6:8], "big")
    # Skip any fragment: the UDP header and payload are not whole.
    if ip[9] != _PROTOCOL_UDP or header_length < 20 or flags_offset & 0x3FFF:
        return None
    udp = ip[header_length:]
    if len(udp) < 8:
        return None
    src_port, dst_port, udp_length = struct.unpack_from(">HHH", udp)
    if udp_length < 8 or udp_length > len(udp):
        return None
    src = f"{_dotted(ip[12:16])}:{src_port}"
    dst = f"{_dotted(ip[16:20])}:{dst_port}"
    return src, dst, udp[8:udp_length]


def _dotted(address: bytes) -> str:
    return ".".join(str(b) for b in address)


def write_pcap(datagrams: Sequence[Datagram]) -> bytes:
    """Serialize datagrams as a little-endian, nanosecond-resolution Ethernet pcap file."""
    out = bytearray(b"\x4d\x3c\xb2\xa1" + struct.pack("<HHiIII", 2, 4, 0, 0, 65535, _LINKTYPE_ETHERNET))
    for datagram in datagrams:
        frame = _build_frame(datagram)
        seconds, fraction = divmod(datagram.ts_ns, 1_000_000_000)
        out += struct.pack("<IIII", seconds, fraction, len(frame), len(frame)) + frame
    return bytes(out)


def _build_frame(datagram: Datagram) -> bytes:
    src_ip, src_port = _split_endpoint(datagram.src)
    dst_ip, dst_port = _split_endpoint(datagram.dst)
    udp_length = 8 + len(datagram.payload)
    udp = struct.pack(">HHHH", src_port, dst_port, udp_length, 0) + datagram.payload
    header = struct.pack(">BBHHHBBH4s4s", 0x45, 0, 20 + udp_length, 0, 0, 64, _PROTOCOL_UDP, 0, src_ip, dst_ip)
    header = header[:10] + struct.pack(">H", _checksum(header)) + header[12:]
    return _DST_MAC + _SRC_MAC + struct.pack(">H", _ETHERTYPE_IPV4) + header + udp


def _split_endpoint(endpoint: str) -> tuple[bytes, int]:
    host, _, port = endpoint.rpartition(":")
    octets = host.split(".")
    if len(octets) != 4:
        raise ValueError(f"not an IPv4 endpoint: {endpoint!r}")
    return bytes(int(o) for o in octets), int(port)


def _checksum(header: bytes) -> int:
    """Return the Internet checksum of an IPv4 header whose checksum field is zero."""
    total = sum(struct.unpack(">10H", header))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return ~total & 0xFFFF
