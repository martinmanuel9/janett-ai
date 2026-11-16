from opendis.dis7 import EntityStatePdu

from janett_ai.core.dis.codec import encode, parse_header
from janett_ai.core.dis.pdu_types import pdu_type


def test_parse_header_short():
    assert parse_header(b"\x07" * 11) is None


def test_encode_round_trip():
    pdu = EntityStatePdu()
    pdu.exerciseID = 3
    data = encode(pdu)
    header = parse_header(data)
    assert header is not None
    assert header.protocol_version == 7
    assert header.pdu_type == 1
    assert header.protocol_family == 1
    assert header.exercise_id == 3
    assert header.length == len(data)


def test_family_registry():
    assert pdu_type(1).family == 1
    assert pdu_type(2).family == 2
    assert pdu_type(99) is None
