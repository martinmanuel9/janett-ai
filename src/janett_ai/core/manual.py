"""A manual reviewer's verdict on packets for one requirement."""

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
