"""Pydantic models for declarative rules."""

import json
from importlib import resources
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StrictInt, StrictStr, field_validator, model_validator

from janett_ai.core.citations import Citation
from janett_ai.core.records import FieldInfo, Protocol, fields_for
from janett_ai.core.requirements import load_requirements


def _all_fields() -> dict[str, FieldInfo]:
    """Returns the fields of every protocol. A shared name has the same type in both."""
    return {**fields_for("ipv6"), **fields_for("dis")}


def _check_field(name: str) -> str:
    known = _all_fields()
    if name not in known:
        raise ValueError(f"unknown field {name!r}; valid fields are {sorted(known)}")
    return name


def cite_protocol(req_id: str) -> Protocol | None:
    """Returns the protocol a cited requirement ID belongs to, or None for an ID nobody ships.

    IPv6 requirement IDs start with `IP6.`. Any other shipped requirement is DIS.
    """
    if req_id.startswith("IP6."):
        return "ipv6"
    return _requirement_protocols().get(req_id)


PROTOCOL_LABELS: dict[str, str] = {"dis": "DIS", "ipv6": "IPv6"}

_REQ_PROTOCOLS: dict[str, Protocol] = {}


def _requirement_protocols() -> dict[str, Protocol]:
    if not _REQ_PROTOCOLS:
        _REQ_PROTOCOLS.update({r.id: r.protocol for r in load_requirements()})
    return _REQ_PROTOCOLS


_NonEmptyInts = Annotated[list[StrictInt], Field(min_length=1)]
_NonEmptyStrs = Annotated[list[StrictStr], Field(min_length=1)]


class FieldParams(BaseModel):
    """Compares one field with a constant.

    `eq` and `ne` take one value. `in` takes a non-empty list. `range` takes
    `[low, high]`, inclusive, and works on int fields only. Values have the
    field's type: ints for int fields, strings for str fields. Booleans are
    never coerced to ints.
    """

    field: str
    op: Literal["eq", "ne", "in", "range"]
    value: StrictInt | StrictStr | _NonEmptyInts | _NonEmptyStrs

    @field_validator("field")
    @classmethod
    def _known_field(cls, v: str) -> str:
        return _check_field(v)

    @model_validator(mode="after")
    def _value_matches_op(self) -> "FieldParams":
        self.check_types(_all_fields()[self.field].type)
        return self

    def check_types(self, field_type: str) -> None:
        """Checks that the op and value fit a field of `field_type`.

        Raises:
            ValueError: If they don't.
        """
        v = self.value
        if self.op in ("eq", "ne"):
            if isinstance(v, list):
                raise ValueError(f"op {self.op!r} needs a single value")
            items = [v]
        elif not isinstance(v, list):
            raise ValueError(f"op {self.op!r} needs a list value")
        else:
            items = v
        if self.op == "range" and field_type != "int":
            raise ValueError(f"op 'range' needs an int field; {self.field!r} is {field_type}")
        expected = int if field_type == "int" else str
        if not all(isinstance(item, expected) for item in items):
            raise ValueError(f"field {self.field!r} is {field_type}; every value must be {field_type}")
        if self.op == "range" and (len(items) != 2 or items[0] > items[1]):
            raise ValueError("op 'range' needs [low, high] with low <= high")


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


def _param_fields(p: "FieldParams | CrossFieldParams | UniquenessParams") -> list[str]:
    if isinstance(p, FieldParams):
        return [p.field]
    if isinstance(p, CrossFieldParams):
        return [p.left, p.right]
    return [*p.key, p.distinct]


_PARAMS_FOR_KIND: dict[str, type[BaseModel]] = {
    "field": FieldParams,
    "cross_field": CrossFieldParams,
    "uniqueness": UniquenessParams,
}


class RuleDraft(BaseModel):
    """The parts of a rule that an author, human or LLM, writes."""

    id: str
    title: str
    cites: list[str] = Field(
        description="The requirement IDs the rule checks, such as UC1.1. "
        "Passage chunk_ids go in propose_rule's citations argument, not here."
    )
    applies_to: _NonEmptyInts | None
    kind: Literal["field", "cross_field", "uniqueness"]
    protocol: Protocol = "dis"
    params: FieldParams | CrossFieldParams | UniquenessParams
    citations: list[Citation] = []

    @classmethod
    def for_protocol(cls, raw: Any, protocol: Protocol) -> "RuleDraft":
        """Validates `raw` as a draft of `protocol`, whatever `protocol` the author wrote.

        The requirement or capture decides a rule's protocol, never the author.
        Raises ValidationError as `model_validate` does.
        """
        if isinstance(raw, dict):
            raw = {**raw, "protocol": protocol}
        return cls.model_validate(raw)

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
        if self.protocol == "ipv6" and self.applies_to is not None:
            raise ValueError("applies_to must be null for an ipv6 rule; IPv6 records have no PDU type")
        known = fields_for(self.protocol)
        for name in _param_fields(self.params):
            if name not in known:
                raise ValueError(
                    f"unknown field {name!r} for protocol {self.protocol!r}; valid fields are {sorted(known)}"
                )
        if isinstance(self.params, FieldParams):
            self.params.check_types(known[self.params.field].type)
        for cite in self.cites:
            other = cite_protocol(cite)
            if other is not None and other != self.protocol:
                raise ValueError(
                    f"{PROTOCOL_LABELS[self.protocol]} rule {self.id} can't cite {cite}; "
                    f"{cite} is a requirement for {PROTOCOL_LABELS[other]}"
                )
        return self


class Rule(RuleDraft):
    """A rule with its review state."""

    version: int
    status: Literal["draft", "reviewed", "approved", "retired"]
    author: Literal["seed", "llm"]


class Verdict(BaseModel):
    """The result of evaluating one rule over a capture."""

    rule_id: str
    rule_version: int
    outcome: Literal["pass", "fail", "not_applicable", "not_evaluated", "error"]
    checked: int
    failed: int
    not_evaluated: int = 0
    packets: list[int]
    detail: str


def _inline_refs(node: Any, defs: dict) -> Any:
    """Returns the schema with each `#/$defs/` reference replaced by its definition."""
    if isinstance(node, list):
        return [_inline_refs(item, defs) for item in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        return _inline_refs(defs[node["$ref"].removeprefix("#/$defs/")], defs)
    return {key: _inline_refs(value, defs) for key, value in node.items()}


def rule_json_schema() -> dict:
    """Returns the JSON Schema of a rule without `status`, `author`, `version`, and `citations`.

    Use it in LLM prompts, so the model drafts only the fields it controls. Citations are checked
    separately, so the agent passes them beside the rule. The definitions are inline, because a tool
    nests this schema, where a `#/$defs/` reference points to nothing.
    """
    schema = RuleDraft.model_json_schema()
    schema["properties"].pop("citations")
    return _inline_refs(schema, schema.pop("$defs"))


def load_seed_rules() -> list[Rule]:
    """Returns the approved seed rules that ship with the package, DIS first, then IPv6."""
    rules: list[Rule] = []
    for package in ("janett_ai.core.rules", "janett_ai.core.ipv6"):
        raw = resources.files(package).joinpath("seed_rules.json").read_text(encoding="utf-8")
        rules.extend(Rule.model_validate(item) for item in json.loads(raw))
    return rules
