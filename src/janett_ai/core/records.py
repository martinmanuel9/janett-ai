"""Flatten datagrams into the records that conformance rules check."""

import struct
from dataclasses import dataclass
from typing import Literal

from janett_ai.core.capture import DEFAULT_DIS_PORTS, Capture, Datagram, is_dis
from janett_ai.core.dis.codec import HEADER_LEN, parse_header
from janett_ai.core.dis.pdu_types import pdu_type

_STATUS_OFFSET = 10
_ENTITY_STATE = 1
_ENTITY_ID_END = 18


@dataclass(frozen=True)
class FieldInfo:
    """The value type of a record field and what it holds."""

    type: Literal["int", "str"]
    description: str


FIELDS: dict[str, FieldInfo] = {
    "index": FieldInfo("int", "Position of the datagram in the capture, starting at 0."),
    "ts_ns": FieldInfo("int", "Capture time in nanoseconds since the Unix epoch."),
    "src": FieldInfo("str", "Source address and port, as host:port."),
    "dst": FieldInfo("str", "Destination address and port, as host:port."),
    "datagram_length": FieldInfo("int", "Number of payload bytes actually captured."),
    "protocol_version": FieldInfo("int", "DIS protocol version from the header."),
    "exercise_id": FieldInfo("int", "Exercise ID from the header."),
    "pdu_type": FieldInfo("int", "PDU type number from the header."),
    "protocol_family": FieldInfo("int", "Protocol family number from the header."),
    "timestamp": FieldInfo("int", "Raw timestamp field from the header."),
    "length": FieldInfo("int", "PDU length in bytes that the header declares."),
    "pdu_status": FieldInfo("int", "PDU status byte (header byte 10)."),
    "status_tei": FieldInfo("int", "Transferred entity indicator, bit 0 of the PDU status."),
    "status_lvc": FieldInfo("int", "Live, virtual, constructive indicator, bits 1-2 of the PDU status."),
    "status_cei": FieldInfo("int", "Coupled extension indicator, bit 3 of the PDU status."),
    "expected_family": FieldInfo("int", "Protocol family that the registry expects for this PDU type."),
    "entity_site": FieldInfo("int", "Site number of the entity ID, for Entity State PDUs only."),
    "entity_app": FieldInfo("int", "Application number of the entity ID, for Entity State PDUs only."),
    "entity_number": FieldInfo("int", "Entity number of the entity ID, for Entity State PDUs only."),
}


Protocol = Literal["dis", "ipv6"]


def fields_for(protocol: Protocol) -> dict[str, FieldInfo]:
    """Returns the record fields of `protocol`."""
    if protocol == "dis":
        return FIELDS
    from janett_ai.core.ipv6.fields import IPV6_FIELDS  # deferred: ipv6.fields imports this module

    return IPV6_FIELDS


def to_record(d: Datagram) -> dict[str, int | str | None]:
    """Flattens `d` into a record with exactly the keys in `FIELDS`.

    Fields that the payload is too short to hold are None.
    """
    record: dict[str, int | str | None] = dict.fromkeys(FIELDS)
    record.update(
        index=d.index,
        ts_ns=d.ts_ns,
        src=d.src,
        dst=d.dst,
        datagram_length=len(d.payload),
    )
    header = parse_header(d.payload)
    if header is None:
        return record
    record.update(
        protocol_version=header.protocol_version,
        exercise_id=header.exercise_id,
        pdu_type=header.pdu_type,
        protocol_family=header.protocol_family,
        timestamp=header.timestamp,
        length=header.length,
    )
    status = d.payload[_STATUS_OFFSET]
    record.update(
        pdu_status=status,
        status_tei=status & 0b1,
        status_lvc=(status >> 1) & 0b11,
        status_cei=(status >> 3) & 0b1,
    )
    registered = pdu_type(header.pdu_type)
    if registered is not None:
        record["expected_family"] = registered.family
    if header.pdu_type == _ENTITY_STATE and len(d.payload) >= _ENTITY_ID_END:
        site, app, number = struct.unpack(">HHH", d.payload[HEADER_LEN:_ENTITY_ID_END])
        record.update(entity_site=site, entity_app=app, entity_number=number)
    return record


def capture_records(
    capture: Capture, dis_ports: frozenset[int] = DEFAULT_DIS_PORTS
) -> tuple[list[dict[str, int | str | None]], int]:
    """Returns the records of the DIS datagrams in `capture` and the count of other datagrams.

    A datagram is DIS when its source port or destination port is in `dis_ports`.
    Each record keeps the datagram's index in the capture.
    """
    records = [to_record(d) for d in capture.datagrams if is_dis(d, dis_ports)]
    return records, len(capture.datagrams) - len(records)
