# Copied from dis-janett packages/dis_pack/src/janett_dis/codec.py at 60b5296.
"""Encode DIS 7 PDUs on top of opendis, and parse the 12-byte header."""

import io
import struct
from dataclasses import dataclass

from opendis.dis7 import EntityStatePdu, PduSuperclass
from opendis.stream import DataInputStream, DataOutputStream

HEADER_LEN = 12
_LENGTH_OFFSET = 8


@dataclass(frozen=True)
class Header:
    """The 12-byte PDU header, common to DIS 6 and DIS 7."""

    protocol_version: int
    exercise_id: int
    pdu_type: int
    protocol_family: int
    timestamp: int
    length: int


def parse_header(data: bytes) -> Header | None:
    """Parses the PDU header, or returns None if `data` is shorter than 12 bytes."""
    if len(data) < HEADER_LEN:
        return None
    return Header(*struct.unpack(">BBBBIH2x", data[:HEADER_LEN]))


def encode(pdu: PduSuperclass) -> bytes:
    """Serializes `pdu` and writes the total length into header bytes 8-9.

    opendis doesn't set the length field itself.
    """
    buf = io.BytesIO()
    pdu.serialize(DataOutputStream(buf))
    data = bytearray(buf.getvalue())
    struct.pack_into(">H", data, _LENGTH_OFFSET, len(data))
    return bytes(data)


def decode_entity_state(data: bytes) -> EntityStatePdu | None:
    """Decodes an Entity State PDU for display, or returns None when `data` doesn't decode as one.

    Display only: no rule reads the result, so conformance checks keep working from the header bytes.
    """
    pdu = EntityStatePdu()
    try:
        pdu.parse(DataInputStream(io.BytesIO(data)))
    except (struct.error, EOFError, ValueError, IndexError):  # opendis raises these for short or odd bytes
        return None
    return pdu
