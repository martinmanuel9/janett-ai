"""Readable labels for record fields, shared by the packet sections and the UI's packet grid and rule sentences."""

from janett_ai.core.ipv6.fields import IPV6_FIELDS
from janett_ai.core.records import FIELDS

_LABELS = {
    "index": "#",
    "src": "Sender",
    "dst": "Destination",
    "ts_ns": "Capture time (ns)",
    "pdu_type": "PDU type",
    "pdu_status": "PDU status",
    "protocol_version": "Protocol version",
    "exercise_id": "Exercise ID",
    "protocol_family": "Protocol family",
    "expected_family": "Expected family",
    "length": "Declared length (bytes)",
    "datagram_length": "Captured length (bytes)",
    "status_lvc": "LVC",
    "status_tei": "TEI",
    "status_cei": "CEI",
    "entity_site": "Site",
    "entity_app": "App",
    "entity_number": "Entity",
    # IPv6. `src` and `dst` keep the labels above.
    "version": "IP version",
    "traffic_class": "Traffic class",
    "flow_label": "Flow label",
    "payload_length": "Payload length (bytes)",
    "next_header": "Next header",
    "hop_limit": "Hop limit",
    "src_port": "Source port",
    "dst_port": "Destination port",
    "final_next_header": "Next header after extensions",
    "upper_protocol": "Upper-layer protocol",
    "captured_payload_length": "Captured payload length (bytes)",
    "capture_complete": "Capture complete",
    "icmp_type": "ICMPv6 type",
    "icmp_code": "ICMPv6 code",
    "src_is_multicast": "Source is multicast",
    "dst_is_multicast": "Destination is multicast",
}


def field_label(field: str) -> str:
    """Returns a record field's readable label, such as "Declared length (bytes)".

    A field without a label gets its name in sentence case.
    """
    if field in _LABELS:
        return _LABELS[field]
    words = field.replace("_", " ")
    return words[:1].upper() + words[1:]


FIELD_LABELS: dict[str, str] = {name: field_label(name) for name in {**FIELDS, **IPV6_FIELDS}}
