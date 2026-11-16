"""Pydantic models for declarative rules."""

import json
from importlib import resources
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from janett_ai.core.records import FIELDS


def _check_field(name: str) -> str:
    if name not in FIELDS:
        raise ValueError(f"unknown field {name!r}; valid fields are {sorted(FIELDS)}")
    return name


class FieldParams(BaseModel):
    """Compares one field with a constant.

    `eq` and `ne` take an int. `in` takes a list of ints. `range` takes
    `[low, high]`, inclusive.
    """

    field: str
    op: Literal["eq", "ne", "in", "range"]
    value: int | list[int]

    @field_validator("field")
    @classmethod
    def _known_field(cls, v: str) -> str:
        return _check_field(v)

    @model_validator(mode="after")
    def _value_matches_op(self) -> "FieldParams":
        v = self.value
        if self.op in ("eq", "ne"):
            if not isinstance(v, int):
                raise ValueError(f"op {self.op!r} needs an int value")
        elif not isinstance(v, list):
            raise ValueError(f"op {self.op!r} needs a list value")
        elif self.op == "range" and (len(v) != 2 or v[0] > v[1]):
            raise ValueError("op 'range' needs [low, high] with low <= high")
        return self


class CrossFieldParams(BaseModel):
    """Passes when two fields of a record are equal."""

    left: str
    right: str

    @field_validator("left", "right")
    @classmethod
    def _known_field(cls, v: str) -> str:
        return _check_field(v)


class UniquenessParams(BaseModel):
    """Limits how many distinct `distinct` values each `key` group holds."""

    key: list[str]
    distinct: str
    max_distinct: int = Field(1, ge=1)

    @field_validator("key")
    @classmethod
    def _known_keys(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("key needs at least one field")
        for name in v:
            _check_field(name)
        return v

    @field_validator("distinct")
    @classmethod
    def _known_distinct(cls, v: str) -> str:
        return _check_field(v)


_PARAMS_FOR_KIND: dict[str, type[BaseModel]] = {
    "field": FieldParams,
    "cross_field": CrossFieldParams,
    "uniqueness": UniquenessParams,
}


class RuleDraft(BaseModel):
    """The parts of a rule that an author, human or LLM, writes."""

    id: str
    title: str
    cites: list[str]
    applies_to: list[int] | None
    kind: Literal["field", "cross_field", "uniqueness"]
    params: FieldParams | CrossFieldParams | UniquenessParams

    @model_validator(mode="before")
    @classmethod
    def _parse_params_for_kind(cls, data: Any) -> Any:
        """Parses `params` as the class for `kind`, so a union can't pick the wrong one."""
        if isinstance(data, dict) and isinstance(data.get("params"), dict):
            params_cls = _PARAMS_FOR_KIND.get(data.get("kind"))
            if params_cls is not None:
                data = {**data, "params": params_cls.model_validate(data["params"])}
        return data

    @model_validator(mode="after")
    def _params_match_kind(self) -> "RuleDraft":
        expected = _PARAMS_FOR_KIND[self.kind]
        if not isinstance(self.params, expected):
            raise ValueError(f"kind {self.kind!r} needs {expected.__name__}")  # noqa: TRY004
        return self


class Rule(RuleDraft):
    """A rule with its review state."""

    version: int
    status: Literal["draft", "reviewed", "approved"]
    author: Literal["seed", "llm"]


class Verdict(BaseModel):
    """The result of evaluating one rule over a capture."""

    rule_id: str
    rule_version: int
    outcome: Literal["pass", "fail", "not_applicable"]
    checked: int
    failed: int
    packets: list[int]
    detail: str


def rule_json_schema() -> dict:
    """Returns the JSON Schema of a rule without `status`, `author`, and `version`.

    Use it in LLM prompts, so the model drafts only the fields it controls.
    """
    return RuleDraft.model_json_schema()


def load_seed_rules() -> list[Rule]:
    """Returns the approved seed rules that ship with the package."""
    raw = resources.files("janett_ai.core.rules").joinpath("seed_rules.json").read_text(encoding="utf-8")
    return [Rule.model_validate(item) for item in json.loads(raw)]
