"""Draft rules, critique them, and explain verdicts with an LLM.

The LLM never decides a verdict. Fixed code evaluates rules; the LLM only drafts,
reviews, and explains.
"""

import json
import re
from typing import Literal

from pydantic import BaseModel, ValidationError

from janett_ai.core.provider import Provider, ProviderError
from janett_ai.core.records import Protocol, fields_for
from janett_ai.core.requirements import Requirement
from janett_ai.core.rules.model import Rule, RuleDraft, Verdict
from janett_ai.core.spec import SpecExcerpt

MAX_EXPLAIN_RECORDS = 5

DRAFT_SYSTEM = """\
You draft declarative conformance rules for {protocol_name} network captures.
A rule must be checkable from the header fields of a single datagram, or from
groupings across records. Do not draft rules that need payload parsing or a
state machine. Prefer the simplest kind that expresses the requirement.

Record fields (use only these names):
{fields}

Rule kinds, one example each:
- field: compares one field with a constant. Ops: eq, ne (one value), in (a non-empty list),
  range ([low, high], inclusive). Values match the field's type: ints for int fields,
  strings for str fields. range works on int fields only.
  {{"id": "AI-UC1.1-version", "title": "Protocol version is 7", "cites": ["UC1.1"], "applies_to": null, "kind": "field", "params": {{"field": "protocol_version", "op": "eq", "value": 7}}}}
- cross_field: passes when two fields of a record are equal.
  {{"id": "AI-UC1.3-family", "title": "Family matches PDU type", "cites": ["UC1.3"], "applies_to": null, "kind": "cross_field", "params": {{"left": "protocol_family", "right": "expected_family"}}}}
- uniqueness: each `key` group holds at most `max_distinct` distinct `distinct` values.
  {{"id": "AI-UC1.1-stable", "title": "One version per source", "cites": ["UC1.1"], "applies_to": null, "kind": "uniqueness", "params": {{"key": ["src"], "distinct": "protocol_version", "max_distinct": 1}}}}

`applies_to` is a non-empty list of PDU type numbers, or null for all PDUs. Cite the
requirement ID in `cites`. Return {{"rules": [...]}} and nothing else.
{protocol_note}"""

_PROTOCOL_NAMES = {"dis": "DIS (IEEE 1278.1)", "ipv6": "IPv6 (RFC 8200 and RFC 4291)"}
_PROTOCOL_NOTES = {
    "dis": "",
    "ipv6": (
        "\nThe examples above use DIS fields. For IPv6, use the record fields listed above and omit `applies_to`.\n"
        "A field that is None in a record is never a pass, so a rule must not treat a missing value as conforming.\n"
        "Use the derived fields where they fit: `src_is_multicast`, `final_next_header`, and `upper_protocol`.\n"
    ),
}

DRAFT_USER = """\
Requirement {id}: {title}
{text}

Spec excerpts:
{excerpts}
"""

RETRY_USER = """\

Your previous answer was rejected. Fix these validation errors and answer again:
{errors}
"""

CRITIQUE_SYSTEM = """\
You review one drafted conformance rule against its requirement and spec excerpts.
Answer "accept" when the rule checks what the requirement says. Answer "revise"
when it checks too much, too little, or the wrong field, and say why in `remarks`.
Return {"verdict": "accept" | "revise", "remarks": [short strings]}.
"""

CRITIQUE_USER = """\
Requirement {id}: {title}
{text}

Spec excerpts:
{excerpts}

Rule:
{rule}
"""

EXPLAIN_SYSTEM = """\
You explain a conformance verdict to an engineer. The verdict comes from code and
is final. Explain it; never re-judge it and never contradict it. Cite packet
numbers and field values from the records you are given, and no others. Keep it
short. Return {"explanation": "..."}.
"""

EXPLAIN_USER = """\
Requirement {id}: {title}
{text}

Rule:
{rule}

Verdict (from code):
{verdict}

Failing records (up to {cap} of {total}):
{records}
"""


# Characters a drafted rule ID may keep; it appears in URL paths and file names.
_UNSAFE_ID_CHARS = re.compile(r"[^A-Za-z0-9._-]")


class _DraftResponse(BaseModel):
    rules: list[RuleDraft]


_DRAFT_SCHEMA = _DraftResponse.model_json_schema()
_CRITIQUE_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["accept", "revise"]},
        "remarks": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["verdict", "remarks"],
}
_EXPLAIN_SCHEMA = {"type": "object", "properties": {"explanation": {"type": "string"}}, "required": ["explanation"]}


class DraftError(Exception):
    """Drafting failed twice. `raw` holds each attempt's output; `errors` the failure reasons."""

    def __init__(self, raw: list[str], errors: list[str]):
        super().__init__("could not draft a valid rule: " + "; ".join(errors))
        self.raw = raw
        self.errors = errors


class Critique(BaseModel):
    verdict: Literal["accept", "revise"]
    remarks: list[str]


def _format_excerpts(excerpts: list[SpecExcerpt]) -> str:
    if not excerpts:
        return "(none)"
    # A DIS page is a number; an RFC section label such as "8200 §3" says what it is.
    return "\n\n".join(f"[{f'p. {e.page}' if isinstance(e.page, int) else e.page}]\n{e.text}" for e in excerpts)


def _format_fields(protocol: Protocol) -> str:
    return "\n".join(f"- {name} ({info.type}): {info.description}" for name, info in fields_for(protocol).items())


def _parse_rules(response: dict, requirement: Requirement) -> list[RuleDraft]:
    items = response.get("rules")
    if not isinstance(items, list) or not items:
        raise ValueError('response needs a non-empty "rules" list')
    drafts: list[RuleDraft] = []
    for i, item in enumerate(items):
        try:
            # The requirement decides the protocol, never the LLM. Nothing checks citations here, so drop them.
            if isinstance(item, dict):
                item = {k: v for k, v in item.items() if k != "citations"}
            drafts.append(RuleDraft.for_protocol(item, requirement.protocol))
        except ValidationError as exc:
            raise ValueError(f"rules[{i}]: {exc}") from exc
    return drafts


def finalize_drafts(drafts: list[RuleDraft], requirement: Requirement) -> list[Rule]:
    """Makes drafts into rules: safe, unique `AI-` IDs that cite only `requirement`.

    `cites` is replaced, because the LLM may cite section numbers or other
    requirements, and explanations and scores read `cites` as requirement IDs.
    """
    seen: set[str] = set()
    rules: list[Rule] = []
    for draft in drafts:
        if draft.protocol != requirement.protocol:
            raise ValueError(
                f"draft {draft.id} is for {draft.protocol}, but {requirement.id} is {requirement.protocol}"
            )
        safe = _UNSAFE_ID_CHARS.sub("-", draft.id)
        base = safe if safe.startswith("AI-") else f"AI-{safe}"
        rule_id, n = base, 1
        while rule_id in seen:
            n += 1
            rule_id = f"{base}-{n}"
        seen.add(rule_id)
        rules.append(
            Rule(
                **{**draft.model_dump(), "id": rule_id, "cites": [requirement.id]},
                version=1,
                status="draft",
                author="llm",
            )
        )
    return rules


def draft_rules(provider: Provider, requirement: Requirement, excerpts: list[SpecExcerpt]) -> list[Rule]:
    """Drafts rules for one requirement. Retries once with the validation errors.

    Raises ValueError for a requirement that is not drafted yet, and DraftError
    after two failed attempts.
    """
    if requirement.drafting == "later":
        raise ValueError(f"{requirement.id} is not drafted yet (drafting == 'later')")
    system = DRAFT_SYSTEM.format(
        protocol_name=_PROTOCOL_NAMES[requirement.protocol],
        fields=_format_fields(requirement.protocol),
        protocol_note=_PROTOCOL_NOTES[requirement.protocol],
    )
    user = DRAFT_USER.format(
        id=requirement.id, title=requirement.title, text=requirement.text, excerpts=_format_excerpts(excerpts)
    )
    raws: list[str] = []
    errors: list[str] = []
    for attempt in range(2):
        prompt = user if attempt == 0 else user + RETRY_USER.format(errors="\n".join(errors))
        try:
            response = provider.complete_json(system, prompt, _DRAFT_SCHEMA)
        except ProviderError as exc:
            raws.append(exc.raw)
            errors.append(str(exc))
            continue
        raws.append(json.dumps(response))
        try:
            return finalize_drafts(_parse_rules(response, requirement), requirement)
        except ValueError as exc:
            errors.append(str(exc))
    raise DraftError(raws, errors)


def critique(provider: Provider, rule: Rule, requirement: Requirement, excerpts: list[SpecExcerpt]) -> Critique:
    """Asks the LLM to review a drafted rule. Raises ProviderError for an unusable answer."""
    user = CRITIQUE_USER.format(
        id=requirement.id,
        title=requirement.title,
        text=requirement.text,
        excerpts=_format_excerpts(excerpts),
        rule=rule.model_dump_json(indent=2),
    )
    response = provider.complete_json(CRITIQUE_SYSTEM, user, _CRITIQUE_SCHEMA)
    try:
        return Critique.model_validate(response)
    except ValidationError as exc:
        raise ProviderError(raw=json.dumps(response), message=f"unusable critique: {exc}") from exc


def explain(provider: Provider, verdict: Verdict, rule: Rule, requirement: Requirement, records: list[dict]) -> str:
    """Asks the LLM to explain a verdict. Sends at most 5 failing records."""
    user = EXPLAIN_USER.format(
        id=requirement.id,
        title=requirement.title,
        text=requirement.text,
        rule=rule.model_dump_json(indent=2),
        verdict=verdict.model_dump_json(indent=2),
        cap=MAX_EXPLAIN_RECORDS,
        total=len(records),
        records="\n".join(json.dumps(r) for r in records[:MAX_EXPLAIN_RECORDS]),
    )
    response = provider.complete_json(EXPLAIN_SYSTEM, user, _EXPLAIN_SCHEMA)
    explanation = response.get("explanation")
    if not isinstance(explanation, str):
        raise ProviderError(raw=json.dumps(response), message="explanation missing from response")
    return explanation
