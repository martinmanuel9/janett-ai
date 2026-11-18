"""Skills: guidance that an agent reads before it analyzes a capture.

A skill is a `SKILL.md` file: YAML frontmatter, then a Markdown body. A `protocol` skill briefs Planning on the
requirements it covers. A `style` skill says how every role writes, and every role reads it (D85).
"""

import re
from importlib import resources
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from janett_ai.core.requirements import load_requirements

AGENT_TOOLS: tuple[str, ...] = (
    "list_requirements",
    "capture_summary",
    "query_packets",
    "search_spec",
    "propose_rule",
    "trial_run",
    "finish",
)

# Tools that every run is offered, whatever its skill lists. They are read-only and never appear in a skill's `tools`.
PLATFORM_TOOLS: tuple[str, ...] = ("search_requirements",)

# A style skill joins every role's system prompt, so it stays short enough for an 8K context window (D85).
STYLE_LIMIT = 800

_FRONTMATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)(.*)\Z", re.DOTALL)


class Skill(BaseModel):
    """A named set of guidance. A `protocol` skill covers requirements; a `style` skill covers none."""

    name: str = Field(pattern=r"^[a-z0-9-]+$")
    kind: Literal["protocol", "style"] = "protocol"
    description: str
    covers: list[str] = []
    tools: list[str] = []
    rule_kinds: list[Literal["field", "cross_field", "uniqueness"]] = []
    body: str

    @field_validator("covers")
    @classmethod
    def _known_requirements(cls, v: list[str]) -> list[str]:
        known = {r.id for r in load_requirements()}
        for req_id in v:
            if req_id not in known:
                raise ValueError(f"unknown requirement {req_id!r}")
        return v

    @field_validator("tools")
    @classmethod
    def _known_tools(cls, v: list[str]) -> list[str]:
        for tool in v:
            if tool in PLATFORM_TOOLS:
                raise ValueError(f"{tool!r} is a platform tool that every run gets; remove it from tools")
            if tool not in AGENT_TOOLS:
                raise ValueError(f"unknown tool {tool!r}; valid tools are {list(AGENT_TOOLS)}")
        return v

    @model_validator(mode="after")
    def _has_finish(self) -> "Skill":
        if self.kind == "style":
            if self.covers or self.tools or self.rule_kinds:
                raise ValueError("a style skill has no covers, tools, or rule_kinds")
            if len(self.body) > STYLE_LIMIT:
                raise ValueError(f"a style skill's body is at most {STYLE_LIMIT} characters, not {len(self.body)}")
            return self
        if not self.covers:
            raise ValueError("covers must name at least one requirement")
        if "finish" not in self.tools:
            raise ValueError("tools must include 'finish'")
        if not {"propose_rule", "trial_run"} <= set(self.tools):
            raise ValueError(
                "tools must include propose_rule and trial_run, because every finding needs a failing trial"
            )
        return self


def parse_skill(text: str) -> Skill:
    """Parses `SKILL.md` text. Raises `ValueError` when the frontmatter is missing or invalid."""
    match = _FRONTMATTER.match(text)
    if match is None:
        raise ValueError("a skill starts with a YAML frontmatter block between two '---' lines")
    try:
        meta = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid frontmatter YAML: {exc}") from exc
    if not isinstance(meta, dict):
        raise ValueError("frontmatter must be a YAML mapping of keys to values")  # noqa: TRY004
    try:
        return Skill.model_validate({**meta, "body": match.group(2).strip("\n")})
    except ValueError as exc:  # pydantic's ValidationError is a ValueError
        raise ValueError(_readable(exc)) from exc


def _readable(exc: ValueError) -> str:
    errors = getattr(exc, "errors", None)
    if errors is None:
        return str(exc)
    return "; ".join(f"{'.'.join(map(str, e['loc'])) or 'skill'}: {e['msg']}" for e in errors(include_url=False))


def render_skill(skill: Skill) -> str:
    """Returns the `SKILL.md` text for `skill`; the inverse of `parse_skill`."""
    meta = skill.model_dump(exclude={"body"})
    if skill.kind == "protocol":
        del meta["kind"]  # the default, so older skill texts stay unchanged
    else:
        meta = {k: v for k, v in meta.items() if v != []}
    # Block style for the keys, flow style for the lists. A style skill has no lists, so it needs block style forced.
    flow = None if skill.kind == "protocol" else False
    front = yaml.safe_dump(meta, sort_keys=False, default_flow_style=flow, width=10_000).rstrip("\n")
    return f"---\n{front}\n---\n{skill.body}\n"


def load_builtin_skills() -> list[Skill]:
    """Returns the skills that ship with the package, sorted by name."""
    root = resources.files("janett_ai").joinpath("skills")
    skills = [
        parse_skill(entry.joinpath("SKILL.md").read_text(encoding="utf-8"))
        for entry in root.iterdir()
        if entry.joinpath("SKILL.md").is_file()
    ]
    return sorted(skills, key=lambda s: s.name)
