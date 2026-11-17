"""Split a packet into the protocol sections that the packet grid and the packet inspector show.

A DIS datagram reads as Capture, PDU header, and PDU body. An IPv6 packet reads as Capture, IPv6 header, Extension
headers, Upper layer, and Derived. Every value is formatted for reading only: nothing here judges a value, so the
views never hint at a planted fault (D34, D46).
"""

from datetime import UTC, datetime

from pydantic import BaseModel

from janett_ai.core.capture import read_pcap
from janett_ai.core.dis.codec import HEADER_LEN, decode_entity_state
from janett_ai.core.dis.pdu_types import pdu_type
from janett_ai.core.ipv6.csv_import import ipv6_csv_records
from janett_ai.core.ipv6.packets import ipv6_packet, walk_extension_headers
from janett_ai.core.labels import field_label
from janett_ai.core.records import Protocol, to_record

_IPV6_HEADER_LEN = 40
_ENTITY_STATE = 1
_HEX_PER_LINE = 16
NOT_PRESENT = "Not present"
BODY_NOT_DECODED = "Body not decoded for this PDU type."
NO_EXTENSIONS = "No extension headers."
CSV_EXTENSIONS = "A CSV doesn't list the extension headers."


class SectionField(BaseModel):
    """One field of a section. `value` is the readable form, such as "Entity State (1)"; `raw` is the stored value."""

    name: str
    label: str
    value: str
    raw: int | str | None


class Section(BaseModel):
    """A protocol section of a packet. `hex` is its bytes, 16 lowercase byte pairs per line, or None without bytes."""

    key: str
    title: str
    fields: list[SectionField]
    hex: str | None


# Each protocol's sections in display order: (key, title, record field names). Every record field is in one section.
GRID_SECTIONS: dict[Protocol, list[tuple[str, str, list[str]]]] = {
    "dis": [
        ("capture", "Capture", ["index", "ts_ns", "src", "dst", "datagram_length"]),
        (
            "header",
            "PDU header",
            [
                "protocol_version",
                "exercise_id",
                "pdu_type",
                "protocol_family",
                "timestamp",
                "length",
                "pdu_status",
                "status_tei",
                "status_lvc",
                "status_cei",
                "expected_family",
            ],
        ),
        ("body", "PDU body", ["entity_site", "entity_app", "entity_number"]),
    ],
    "ipv6": [
        ("capture", "Capture", ["index", "ts_ns", "captured_payload_length", "capture_complete"]),
        (
            "header",
            "IPv6 header",
            ["version", "traffic_class", "flow_label", "payload_length", "next_header", "hop_limit", "src", "dst"],
        ),
        ("extensions", "Extension headers", ["final_next_header"]),
        ("upper", "Upper layer", ["upper_protocol", "src_port", "dst_port", "icmp_type", "icmp_code"]),
        ("derived", "Derived", ["src_is_multicast", "dst_is_multicast"]),
    ],
}

# SISO-REF-010 protocol families (UID 5).
_FAMILIES = {
    0: "Other",
    1: "Entity Information/Interaction",
    2: "Warfare",
    3: "Logistics",
    4: "Radio Communications",
    5: "Simulation Management",
    6: "Distributed Emission Regeneration",
    7: "Entity Management",
    8: "Minefield",
    9: "Synthetic Environment",
    10: "Simulation Management with Reliability",
    11: "Live Entity Information/Interaction",
    12: "Non-Real-Time Protocol",
    13: "Information Operations",
}
_LVC = {0: "No statement", 1: "Live", 2: "Virtual", 3: "Constructive"}
_TEI = {0: "No difference", 1: "Difference"}
_CEI = {0: "Not coupled", 1: "Coupled"}
_FORCES = {0: "Other", 1: "Friendly", 2: "Opposing", 3: "Neutral"}
_ENTITY_KINDS = {
    0: "Other",
    1: "Platform",
    2: "Munition",
    3: "Life form",
    4: "Environmental",
    5: "Cultural feature",
    6: "Supply",
    7: "Radio",
    8: "Expendable",
    9: "Sensor/emitter",
}
# IPv6 next-header values (IANA protocol numbers) that the parser knows.
_NEXT_HEADERS = {
    0: "Hop-by-hop options",
    6: "TCP",
    17: "UDP",
    43: "Routing",
    44: "Fragment",
    58: "ICMPv6",
    59: "No next header",
    60: "Destination options",
}
_ICMPV6_TYPES = {
    1: "Destination unreachable",
    2: "Packet too big",
    3: "Time exceeded",
    4: "Parameter problem",
    128: "Echo request",
    129: "Echo reply",
    133: "Router solicitation",
    134: "Router advertisement",
    135: "Neighbor solicitation",
    136: "Neighbor advertisement",
    137: "Redirect",
}
_BYTES = {"datagram_length", "length", "payload_length", "captured_payload_length"}
_YES_NO = {"capture_complete", "src_is_multicast", "dst_is_multicast"}
_NAMED = {
    "protocol_family": _FAMILIES,
    "expected_family": _FAMILIES,
    "status_lvc": _LVC,
    "status_tei": _TEI,
    "status_cei": _CEI,
    "next_header": _NEXT_HEADERS,
    "final_next_header": _NEXT_HEADERS,
    "upper_protocol": _NEXT_HEADERS,
    "icmp_type": _ICMPV6_TYPES,
}


def packet_sections(protocol: Protocol, fmt: str, raw: bytes, index: int) -> list[Section]:
    """Returns the sections of the packet whose record index is `index`, from a stored capture's bytes.

    `fmt` is "pcap" or "csv". A CSV row's sections have no bytes. Raises `IndexError` when there's no such packet,
    and `PcapError` or `CsvError` when the bytes can't be read.
    """
    if index < 0:
        raise IndexError(f"no packet {index}")
    if protocol == "dis":
        return _dis_sections(raw, index)
    if fmt == "csv":
        records = ipv6_csv_records(raw)[0]
        if index >= len(records):
            raise IndexError(f"no packet {index}")
        return _ipv6_sections(records[index], None)
    record, packet = ipv6_packet(raw, index)
    return _ipv6_sections(record, packet)


def hex_lines(data: bytes) -> str | None:
    """Formats bytes as space-separated lowercase pairs, 16 per line, or returns None for no bytes."""
    if not data:
        return None
    return "\n".join(data[i : i + _HEX_PER_LINE].hex(" ") for i in range(0, len(data), _HEX_PER_LINE))


def _field(name: str, value: int | str | None) -> SectionField:
    return SectionField(name=name, label=field_label(name), value=_readable(name, value), raw=value)


def _named(names: dict[int, str], value: int) -> str:
    return f"{names[value]} ({value})" if value in names else str(value)


def _readable(name: str, value: int | str | None) -> str:
    """Formats a record value for reading, such as "Entity State (1)", "UDP (17)", or "40 bytes"."""
    if value is None:
        return NOT_PRESENT
    if isinstance(value, str):
        return value
    if name == "pdu_type":
        registered = pdu_type(value)
        return f"{registered.name} ({value})" if registered else str(value)
    if name in _NAMED:
        return _named(_NAMED[name], value)
    if name in _BYTES:
        return f"{value} {'byte' if value == 1 else 'bytes'}"
    if name in _YES_NO:
        return _named({0: "No", 1: "Yes"}, value)
    if name == "ts_ns":
        seconds, nanoseconds = divmod(value, 1_000_000_000)
        return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%d %H:%M:%S") + f".{nanoseconds:09d} UTC"
    if name == "timestamp":
        kind = "absolute" if value & 1 else "relative"
        return f"{(value >> 1) * 3600 / 2**31:.6f} s past the hour, {kind}"
    if name == "pdu_status":
        return f"{value >> 4:04b} {value & 0xF:04b}"
    if name == "traffic_class":
        return f"0x{value:02x}"
    if name == "flow_label":
        return f"0x{value:05x}"
    return str(value)


def _record_fields(names: list[str], record: dict) -> list[SectionField]:
    return [_field(name, record.get(name)) for name in names]


def _titles(protocol: Protocol) -> dict[str, tuple[str, list[str]]]:
    return {key: (title, names) for key, title, names in GRID_SECTIONS[protocol]}


# DIS


def _dis_sections(raw: bytes, index: int) -> list[Section]:
    datagrams = read_pcap(raw).datagrams
    if index >= len(datagrams):
        raise IndexError(f"no packet {index}")
    datagram = datagrams[index]
    record = to_record(datagram)
    payload = datagram.payload
    titles = _titles("dis")
    capture_title, capture_names = titles["capture"]
    header_title, header_names = titles["header"]
    body_title, body_names = titles["body"]
    return [
        # The capture's fields come from the pcap record and the IPv4 and UDP headers, which a datagram doesn't keep.
        Section(key="capture", title=capture_title, fields=_record_fields(capture_names, record), hex=None),
        Section(
            key="header",
            title=header_title,
            fields=_record_fields(header_names, record),
            hex=hex_lines(payload[:HEADER_LEN]),
        ),
        Section(
            key="body",
            title=body_title,
            fields=_body_fields(record, payload, body_names),
            hex=hex_lines(payload[HEADER_LEN:]),
        ),
    ]


def _body_fields(record: dict, payload: bytes, entity_names: list[str]) -> list[SectionField]:
    """Decodes an Entity State body in full; any other body shows its entity ID, when present, and a note."""
    entity_id = [_field(name, record[name]) for name in entity_names if record[name] is not None]
    pdu = decode_entity_state(payload) if record["pdu_type"] == _ENTITY_STATE else None
    if pdu is None:
        return [*entity_id, SectionField(name="body_note", label="Body", value=BODY_NOT_DECODED, raw=None)]
    kind = pdu.entityType
    type_numbers = (
        kind.entityKind,
        kind.domain,
        kind.country,
        kind.category,
        kind.subcategory,
        kind.specific,
        kind.extra,
    )
    marking = bytes(c & 0xFF for c in pdu.marking.characters).rstrip(b"\x00").decode("ascii", "replace")
    location, orientation, velocity = pdu.entityLocation, pdu.entityOrientation, pdu.entityLinearVelocity
    return [
        *entity_id,
        SectionField(name="force_id", label="Force", value=_named(_FORCES, pdu.forceId), raw=pdu.forceId),
        SectionField(
            name="entity_type",
            label="Entity type",
            value=f"{_named(_ENTITY_KINDS, kind.entityKind)}, domain {kind.domain}, country {kind.country},"
            f" category {kind.category}, subcategory {kind.subcategory}, specific {kind.specific}, extra {kind.extra}",
            raw=":".join(map(str, type_numbers)),
        ),
        SectionField(name="marking", label="Marking", value=marking or "Blank", raw=marking),
        _vector("location", "Location", (location.x, location.y, location.z), ("x", "y", "z"), "m"),
        _vector(
            "orientation",
            "Orientation",
            (orientation.psi, orientation.theta, orientation.phi),
            ("psi", "theta", "phi"),
            "rad",
        ),
        _vector("velocity", "Velocity", (velocity.x, velocity.y, velocity.z), ("x", "y", "z"), "m/s"),
    ]


def _vector(name: str, label: str, values: tuple[float, ...], axes: tuple[str, ...], unit: str) -> SectionField:
    shown = ", ".join(f"{axis} {value:.3f}" for axis, value in zip(axes, values, strict=True))
    return SectionField(name=name, label=label, value=f"{shown} {unit}", raw=", ".join(map(repr, values)))


# IPv6


def _ipv6_sections(record: dict, packet: bytes | None) -> list[Section]:
    """Builds the sections of one IPv6 record; `packet` is its bytes from the base header on, or None for a CSV row."""
    titles = _titles("ipv6")
    sections = {
        key: Section(key=key, title=title, fields=_record_fields(names, record), hex=None)
        for key, (title, names) in titles.items()
    }
    extensions = sections["extensions"]
    if packet is None:
        extensions.fields.insert(0, SectionField(name="chain", label="Chain", value=CSV_EXTENSIONS, raw=None))
        return list(sections.values())
    payload = packet[_IPV6_HEADER_LEN:]
    _, transport, chain = walk_extension_headers(record["next_header"], payload)
    chain_fields = [
        SectionField(
            name=f"extension_{position}",
            label=f"Header {position}",
            value=f"{_named(_NEXT_HEADERS, header)}, {length} bytes",
            raw=header,
        )
        for position, (header, length) in enumerate(chain, start=1)
    ]
    if not chain_fields:
        chain_fields = [SectionField(name="chain", label="Chain", value=NO_EXTENSIONS, raw=None)]
    extensions.fields[:0] = chain_fields
    sections["header"].hex = hex_lines(packet[:_IPV6_HEADER_LEN])
    extensions.hex = hex_lines(payload[: len(payload) - len(transport)])
    sections["upper"].hex = hex_lines(transport)
    return list(sections.values())
