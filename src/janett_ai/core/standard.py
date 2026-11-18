"""Standard requirements imported from dis-janett, and the checks that guard the import.

The requirement texts are licensed. Nothing here puts a text, or any input value, into an error message.
"""

import hashlib
import json
from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, Field, ValidationError


class ImportFailure(Exception):
    """Raised when an export is malformed or fails its manifest. The message never holds input values."""


class StandardRequirement(BaseModel):
    """One requirement of the standard, as dis-janett exports it."""

    requirement_id: str
    revision: int
    text: str
    context: str | None = None
    level: Literal["shall", "should", "may"]
    status: str
    pdu_types: list[int] = Field(default_factory=list)
    fields: list[str] = Field(default_factory=list)
    not_checkable: bool = False
    not_checkable_reason: str | None = None


def manifest_digest(rows: Iterable[StandardRequirement]) -> str:
    """Returns the SHA-256 over `id TAB revision TAB text LF` of each row, sorted bytewise by ID, then revision.

    The export script computes the same value in SQL with `collate "C"`.
    """
    ordered = sorted(rows, key=lambda r: (r.requirement_id.encode("utf-8"), r.revision))
    digest = hashlib.sha256()
    for r in ordered:
        digest.update(f"{r.requirement_id}\t{r.revision}\t{r.text}\n".encode())
    return digest.hexdigest()


def parse_export(lines: Iterable[str]) -> list[StandardRequirement]:
    """Parses a JSON-lines export and checks its closing manifest. Raises `ImportFailure` on any problem."""
    rows: list[StandardRequirement] = []
    manifest: dict | None = None
    number = 0
    for number, raw in enumerate(lines, start=1):
        if not raw.strip():
            continue
        if manifest is not None:
            raise ImportFailure(f"line {number}: data after the manifest line")
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            raise ImportFailure(f"line {number}: not valid JSON") from None
        if not isinstance(obj, dict):
            raise ImportFailure(f"line {number}: not a JSON object")
        if obj.get("manifest") is True:
            manifest = obj
            continue
        try:
            rows.append(StandardRequirement.model_validate(obj))
        except ValidationError as exc:
            rid = obj.get("requirement_id")
            who = f" (requirement_id {rid!r})" if isinstance(rid, str) else ""
            problems = ", ".join(f"{e['type']} at {'.'.join(str(p) for p in e['loc'])}" for e in exc.errors())
            raise ImportFailure(f"line {number}{who}: {problems}") from None
    if manifest is None:
        raise ImportFailure("the export has no manifest line; it may be truncated")
    if manifest.get("count") != len(rows):
        raise ImportFailure(f"the manifest counts {manifest.get('count')} rows but the export has {len(rows)}")
    if manifest.get("sha256") != manifest_digest(rows):
        raise ImportFailure("the manifest sha256 doesn't match the exported rows")
    return rows
