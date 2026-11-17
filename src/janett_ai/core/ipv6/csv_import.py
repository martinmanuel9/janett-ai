"""Read the notebook's IPv6 CSV format into records and ground-truth labels."""

from __future__ import annotations

import csv
import io
import ipaddress
import math
from decimal import Decimal, InvalidOperation

from pydantic import BaseModel

# Header aliases, keyed by Janett field name. Copied from the notebook's `ALIASES`,
# except that `timestamp` is `ts_ns` (the column holds seconds) and the last two
# entries, which the notebook leaves to its default of the field's own name.
CSV_ALIASES: dict[str, list[str]] = {
    "version": ["version", "ipv6.version", "ip_version", "ipv6 version"],
    "traffic_class": ["traffic_class", "traffic class", "ipv6.tclass", "trafficclass"],
    "flow_label": ["flow_label", "flow label", "ipv6.flow", "flowlabel"],
    "payload_length": ["payload_length", "payload length", "ipv6.plen", "payloadlength"],
    "next_header": ["next_header", "next header", "ipv6.nxt", "nextheader"],
    "hop_limit": ["hop_limit", "hop limit", "ipv6.hlim", "hoplimit"],
    "src": ["src", "ipv6.src", "source", "source address", "src_ip", "source_address"],
    "dst": ["dst", "ipv6.dst", "destination", "destination address", "dst_ip", "destination_address"],
    "src_port": ["src_port", "source_port", "tcp.srcport", "udp.srcport"],
    "dst_port": ["dst_port", "destination_port", "tcp.dstport", "udp.dstport"],
    "ts_ns": ["timestamp", "time", "frame.time_epoch"],
    "icmp_type": ["icmp_type", "icmpv6.type", "icmpv6 type"],
    "icmp_code": ["icmp_code", "icmpv6.code", "icmpv6 code"],
    "upper_protocol": ["upper_protocol", "protocol"],
    "captured_payload_length": ["captured_ipv6_payload_length"],
    "capture_complete": ["capture_complete"],
}

_LABEL_COLUMN = "compliance_truth"
_PROTOCOL_NUMBERS = {"TCP": 6, "UDP": 17, "ICMPV6": 58}
_MISSING = {"", "nan", "null", "none", "n/a"}
_TRUE = {"1", "1.0", "true", "yes", "pass", "compliant"}
_FALSE = {"0", "0.0", "false", "no", "fail", "noncompliant", "non-compliant"}
_INTEGER_FIELDS = (
    "version",
    "traffic_class",
    "flow_label",
    "payload_length",
    "next_header",
    "hop_limit",
    "src_port",
    "dst_port",
    "icmp_type",
    "icmp_code",
    "upper_protocol",
    "captured_payload_length",
)


class CsvError(ValueError):
    """The file isn't a CSV this importer accepts."""


class Labels(BaseModel):
    """Ground truth from a CSV's `Compliance_Truth` column, as record indexes.

    `noncompliant` holds the rows labeled 0. `labeled` holds every row with a
    label, 0 or 1. Unlabeled rows are in neither list.
    """

    noncompliant: list[int]
    labeled: list[int]


def ipv6_csv_records(data: bytes, max_rows: int = 5000) -> tuple[list[dict], Labels]:
    """Parse a notebook-format CSV into IPv6 records and labels.

    A record has exactly the keys of `IPV6_FIELDS`. A cell that is empty or isn't
    a number gives `None`. A row whose `capture_complete` is 0 gets `None` for
    `captured_payload_length`, as a pcap does. `src_is_multicast` and
    `dst_is_multicast` are derived, and `final_next_header` equals `next_header`.

    Raises `CsvError` for an unreadable file, a missing `version` or `src` column,
    two columns for one field, or more than `max_rows` rows.
    """
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise CsvError("The file isn't a UTF-8 text file. Upload a CSV.") from error
    if "\x00" in text:
        raise CsvError("The file isn't a text file. Upload a CSV.")
    reader = csv.reader(io.StringIO(text))
    try:
        header = next((row for row in reader if any(cell.strip() for cell in row)), None)
    except csv.Error as error:
        raise CsvError(f"The CSV can't be read: {error}.") from error
    if header is None:
        raise CsvError("The CSV is empty. Upload a file with a header row and one row per packet.")

    columns = _map_columns(header)
    for required in ("version", "src"):
        if required not in columns:
            raise CsvError(f"The CSV has no {required!r} column. Accepted headers: {', '.join(CSV_ALIASES[required])}.")
    label_column = next((i for i, name in enumerate(header) if name.strip().lower() == _LABEL_COLUMN), None)

    records: list[dict] = []
    labels = Labels(noncompliant=[], labeled=[])
    try:
        for row in reader:
            if not any(cell.strip() for cell in row):
                continue
            if len(records) == max_rows:
                raise CsvError(f"The CSV has more than {max_rows} rows. Split the file or upload a smaller capture.")
            index = len(records)
            records.append(_record(index, row, columns))
            label = _flag(_cell(row, label_column))
            if label is not None:
                labels.labeled.append(index)
                if label == 0:
                    labels.noncompliant.append(index)
    except csv.Error as error:
        raise CsvError(f"The CSV can't be read: {error}.") from error
    return records, labels


def _map_columns(header: list[str]) -> dict[str, int]:
    names = [name.strip().lower() for name in header]
    columns: dict[str, int] = {}
    for field, aliases in CSV_ALIASES.items():
        found = list(dict.fromkeys(names.index(alias) for alias in aliases if alias in names))
        if len(found) > 1:
            shown = ", ".join(repr(header[i]) for i in found)
            raise CsvError(f"The CSV has more than one column for {field!r}: {shown}. Keep one.")
        if found:
            columns[field] = found[0]
    return columns


def _cell(row: list[str], column: int | None) -> str | None:
    if column is None or column >= len(row):
        return None
    value = row[column].strip()
    return None if value.lower() in _MISSING else value


def _record(index: int, row: list[str], columns: dict[str, int]) -> dict:
    cells = {field: _cell(row, column) for field, column in columns.items()}
    record: dict = {"index": index, "ts_ns": _seconds_to_ns(cells.get("ts_ns"))}
    for field in ("src", "dst"):
        record[field] = cells.get(field)
    for field in _INTEGER_FIELDS:
        value = cells.get(field)
        if field in ("next_header", "upper_protocol") and value is not None:
            value = str(_PROTOCOL_NUMBERS.get(value.upper(), value))
        record[field] = _integer(value)
    record["final_next_header"] = record["next_header"]
    complete = _flag(cells.get("capture_complete"))
    record["capture_complete"] = complete
    if complete == 0:
        record["captured_payload_length"] = None
    for field in ("src", "dst"):
        record[f"{field}_is_multicast"] = _is_multicast(record[field])
    return record


def _integer(value: str | None) -> int | None:
    """Return `value` as an int, accepting `0x` hex and whole floats like `64.0`, else `None`."""
    if value is None or value.lower() in ("true", "false"):
        return None
    try:
        if value.lower().startswith("0x"):
            return int(value, 16)
        number = float(value)
    except ValueError:
        return None
    return int(number) if math.isfinite(number) and number.is_integer() else None


def _flag(value: str | None) -> int | None:
    if value is None:
        return None
    lowered = value.lower()
    if lowered in _TRUE:
        return 1
    return 0 if lowered in _FALSE else None


def _seconds_to_ns(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(Decimal(value) * 1_000_000_000)
    except (InvalidOperation, ValueError, OverflowError):
        return None


def _is_multicast(address: str | None) -> int | None:
    try:
        return int(ipaddress.IPv6Address(address).is_multicast) if address else None
    except ValueError:
        return None
