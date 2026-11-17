"""Tests for reading notebook-format CSVs into IPv6 records."""

import csv
import io
from pathlib import Path

import pytest

from janett_ai.core.generate import Scenario, generate
from janett_ai.core.ipv6.csv_import import CSV_ALIASES, CsvError, Labels, ipv6_csv_records
from janett_ai.core.ipv6.fields import IPV6_FIELDS

DEMO_CSV = Path(__file__).with_name("notebook_demo.csv").read_bytes()


def _csv(header: list[str], *rows: list[str]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue().encode()


def test_notebook_demo_gives_ten_records_with_exact_keys() -> None:
    records, _ = ipv6_csv_records(DEMO_CSV)
    assert len(records) == 10
    assert all(set(r) == set(IPV6_FIELDS) for r in records)
    assert [r["index"] for r in records] == list(range(10))


def test_notebook_demo_values() -> None:
    records, _ = ipv6_csv_records(DEMO_CSV)
    assert records[0]["ts_ns"] == 1_700_000_000_000_000_000
    assert records[2]["hop_limit"] == 300
    assert records[4]["hop_limit"] is None
    assert records[1]["version"] == 4
    assert (records[0]["src_port"], records[0]["upper_protocol"], records[0]["capture_complete"]) == (4000, 17, 1)
    assert records[2]["icmp_type"] is None
    assert records[3]["src_is_multicast"] == 1
    assert records[0]["src_is_multicast"] == 0
    assert records[0]["final_next_header"] == records[0]["next_header"]


def test_notebook_demo_labels() -> None:
    _, labels = ipv6_csv_records(DEMO_CSV)
    assert labels == Labels(noncompliant=[1, 2, 3, 6, 8], labeled=[0, 1, 2, 3, 5, 6, 8])


def test_incomplete_capture_has_no_captured_length() -> None:
    records, _ = ipv6_csv_records(DEMO_CSV)
    assert records[9]["capture_complete"] == 0
    assert records[9]["captured_payload_length"] is None
    assert records[7]["captured_payload_length"] == 16


def test_alias_headers_map() -> None:
    data = _csv(["IPv6.Version", "Source Address", "IPv6.HLIM", "Time"], ["6", "2001:db8::1", "64", "1.5"])
    records, labels = ipv6_csv_records(data)
    assert (records[0]["version"], records[0]["src"], records[0]["hop_limit"]) == (6, "2001:db8::1", 64)
    assert records[0]["ts_ns"] == 1_500_000_000
    assert labels == Labels(noncompliant=[], labeled=[])


def test_hop_limit_header_alias() -> None:
    records, _ = ipv6_csv_records(_csv(["version", "src", "Hop Limit"], ["6", "::1", "9"]))
    assert records[0]["hop_limit"] == 9


def test_two_columns_for_one_field_are_ambiguous() -> None:
    data = _csv(["version", "src", "IPv6.HLIM", "Hop Limit"], ["6", "::1", "64", "64"])
    with pytest.raises(CsvError, match="more than one column"):
        ipv6_csv_records(data)


def test_booleans_hex_and_float_text() -> None:
    header = ["version", "src", "capture_complete", "flow_label", "src_port", "next_header"]
    data = _csv(header, ["6", "::1", "True", "0x10", "4000.0", "UDP"], ["6", "::1", "False", "", "", "ICMPv6"])
    records, _ = ipv6_csv_records(data)
    assert [r["capture_complete"] for r in records] == [1, 0]
    assert (records[0]["flow_label"], records[0]["src_port"], records[0]["next_header"]) == (16, 4000, 17)
    assert (records[1]["flow_label"], records[1]["src_port"], records[1]["next_header"]) == (None, None, 58)


def test_row_limit() -> None:
    rows = [["6", "::1"]] * 5001
    with pytest.raises(CsvError, match="The CSV has more than 5000 rows"):
        ipv6_csv_records(_csv(["version", "src"], *rows))
    records, _ = ipv6_csv_records(_csv(["version", "src"], *rows[:5000]))
    assert len(records) == 5000


def test_custom_row_limit_in_the_message() -> None:
    with pytest.raises(CsvError, match="more than 2 rows"):
        ipv6_csv_records(_csv(["version", "src"], *[["6", "::1"]] * 3), max_rows=2)


def test_aliases_match_the_notebook() -> None:
    assert CSV_ALIASES["hop_limit"] == ["hop_limit", "hop limit", "ipv6.hlim", "hoplimit"]
    assert CSV_ALIASES["ts_ns"] == ["timestamp", "time", "frame.time_epoch"]
    assert CSV_ALIASES["captured_payload_length"] == ["captured_ipv6_payload_length"]


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\n",
        _csv(["version", "hop_limit"], ["6", "1"]),
        _csv(["src", "hop_limit"], ["::1", "1"]),
        b"\xff\xfe\x00bad",
    ],
    ids=["empty", "blank", "no-src", "no-version", "binary"],
)
def test_wrong_files_raise_csv_error(data: bytes) -> None:
    with pytest.raises(CsvError):
        ipv6_csv_records(data)


def test_pcap_bytes_raise_csv_error() -> None:
    pcap, _ = generate(Scenario())
    with pytest.raises(CsvError):
        ipv6_csv_records(pcap)


def test_csv_error_is_a_value_error() -> None:
    assert issubclass(CsvError, ValueError)
