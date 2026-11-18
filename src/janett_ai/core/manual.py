"""A manual reviewer's verdict on packets for one requirement."""

from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class ManualVerdict(BaseModel):
    """A pass or fail on packets for one requirement, with the reviewer's reason.

    A fail needs a reason. A pass takes an optional note. `field` names the requirement's field
    that the verdict is about. The model trims `reason`.
    """

    requirement: str
    packets: list[int] = Field(min_length=1)
    verdict: Literal["pass", "fail"]
    reason: str = ""
    field: str | None = None

    @model_validator(mode="after")
    def _trim_and_require_reason(self) -> "ManualVerdict":
        self.reason = self.reason.strip()
        if self.verdict == "fail" and not self.reason:
            raise ValueError("A fail needs a reason.")
        return self


NO_REASON = "No reason recorded"


def merge_flags(flags: Iterable[tuple[str, list[int], str]]) -> dict[tuple[str, int], str]:
    """Turns `(requirement, packets, note)` flags into one fail reason per requirement and packet.

    A reason is the trimmed note, or "No reason recorded" when the note is blank. Flags that name
    the same requirement and packet join their reasons with "; ".
    """
    reasons: dict[tuple[str, int], list[str]] = {}
    for requirement, packets, note in flags:
        for packet in dict.fromkeys(packets):
            reasons.setdefault((requirement, packet), []).append(note.strip() or NO_REASON)
    return {key: "; ".join(parts) for key, parts in reasons.items()}
