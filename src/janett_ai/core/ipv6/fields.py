"""The record fields of an IPv6 packet."""

from janett_ai.core.records import FieldInfo

IPV6_FIELDS: dict[str, FieldInfo] = {
    "index": FieldInfo("int", "Position of the packet in the capture, starting at 0."),
    "ts_ns": FieldInfo("int", "Capture time in nanoseconds since the Unix epoch."),
    "src": FieldInfo("str", "Source IPv6 address, without a port."),
    "dst": FieldInfo("str", "Destination IPv6 address, without a port."),
    "version": FieldInfo("int", "IP version from the base header."),
    "traffic_class": FieldInfo("int", "Traffic class from the base header."),
    "flow_label": FieldInfo("int", "Flow label from the base header."),
    "payload_length": FieldInfo("int", "Payload length in bytes that the base header declares."),
    "next_header": FieldInfo("int", "Next header value from the base header."),
    "hop_limit": FieldInfo("int", "Hop limit from the base header."),
    "src_port": FieldInfo("int", "Source port of the upper-layer protocol."),
    "dst_port": FieldInfo("int", "Destination port of the upper-layer protocol."),
    "final_next_header": FieldInfo("int", "Next header value after the last extension header."),
    "upper_protocol": FieldInfo("int", "Upper-layer protocol number, inferred from the payload."),
    "captured_payload_length": FieldInfo("int", "Number of payload bytes actually captured."),
    "capture_complete": FieldInfo("int", "1 when the capture holds the whole packet, else 0."),
    "icmp_type": FieldInfo("int", "ICMPv6 type, for ICMPv6 packets only."),
    "icmp_code": FieldInfo("int", "ICMPv6 code, for ICMPv6 packets only."),
    "src_is_multicast": FieldInfo("int", "1 when the source address is multicast, else 0."),
    "dst_is_multicast": FieldInfo("int", "1 when the destination address is multicast, else 0."),
}
