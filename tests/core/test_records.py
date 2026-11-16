"""Tests for flattening datagrams into records."""

from opendis.dis7 import EntityStatePdu

from janett_ai.core.capture import Datagram
from janett_ai.core.dis.codec import encode
from janett_ai.core.records import FIELDS, to_record


def _entity_state_datagram() -> Datagram:
    pdu = EntityStatePdu()
    pdu.entityID.siteID = 10
    pdu.entityID.applicationID = 20
    pdu.entityID.entityID = 30
    return Datagram(0, 1, "10.0.0.1:3000", "239.1.2.3:3000", encode(pdu))


def _with_byte_10(value: int) -> Datagram:
    payload = bytearray(_entity_state_datagram().payload)
    payload[10] = value
    return Datagram(0, 1, "a", "b", bytes(payload))


def test_entity_state_record() -> None:
    record = to_record(_entity_state_datagram())
    assert record["entity_site"] == 10
    assert record["entity_app"] == 20
    assert record["entity_number"] == 30
    assert record["expected_family"] == 1
    assert record["datagram_length"] == record["length"]


def test_status_bits() -> None:
    record = to_record(_with_byte_10(0b0000_1101))
    assert record["pdu_status"] == 0b1101
    assert record["status_tei"] == 1
    assert record["status_lvc"] == 2
    assert record["status_cei"] == 1


def test_short_payload() -> None:
    record = to_record(Datagram(3, 5, "a", "b", b"\x07" * 8))
    assert record["protocol_version"] is None
    assert record["pdu_status"] is None
    assert record["entity_site"] is None
    assert record["datagram_length"] == 8


def test_unregistered_type_has_no_family() -> None:
    payload = bytearray(_entity_state_datagram().payload)
    payload[2] = 250
    record = to_record(Datagram(0, 1, "a", "b", bytes(payload)))
    assert record["expected_family"] is None
    assert record["entity_site"] is None


def test_fields_documented() -> None:
    assert set(FIELDS) == set(to_record(_entity_state_datagram()))
    assert set(FIELDS) == set(to_record(Datagram(0, 0, "a", "b", b"")))


def test_capture_records_exclude_non_dis() -> None:
    from janett_ai.core.capture import Capture
    from janett_ai.core.records import capture_records

    dis = _entity_state_datagram()
    mdns = Datagram(1, 2, "10.0.0.5:5353", "224.0.0.251:5353", b"\x00" * 40)
    ntp = Datagram(2, 3, "10.0.0.6:123", "10.0.0.7:123", b"\x23" + b"\x00" * 47)
    capture = Capture([dis, mdns, ntp], 0)
    records, non_dis = capture_records(capture)
    assert [r["index"] for r in records] == [0]
    assert non_dis == 2
    records, non_dis = capture_records(capture, frozenset({123}))
    assert [r["index"] for r in records] == [2]
    assert non_dis == 2
