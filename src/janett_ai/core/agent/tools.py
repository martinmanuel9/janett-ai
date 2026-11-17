"""Tools that the agent calls. Each tool returns a dict and never raises.

Only `propose_rule` writes to the database, and only drafts. Trial results are
provisional: they live in the context and are never stored as verdicts.
"""

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from janett_ai.core.drafting import finalize_drafts
from janett_ai.core.provider import ToolSpec
from janett_ai.core.records import Protocol, fields_for
from janett_ai.core.requirements import Requirement, load_requirements
from janett_ai.core.rules.evaluate import evaluate
from janett_ai.core.rules.model import Rule, RuleDraft, Verdict, rule_json_schema
from janett_ai.core.score import Finding
from janett_ai.core.skills import AGENT_TOOLS, Skill
from janett_ai.core.spec import search, spec_indexed
from janett_ai.core.store import Store

MAX_ROWS = 50
DEFAULT_ROWS = 20
MAX_SENDERS = 20
MAX_TRIAL_PACKETS = 50
NO_SPEC_NOTE = "The DIS standard isn't mounted, so there's nothing to search."
NO_RFC_NOTE = "The IPv6 RFCs aren't indexed yet, so there's nothing to search."
_OPS = ("eq", "ne", "lt", "gt", "in")


@dataclass
class AgentContext:
    """The state of one agent run. `findings` stays None until the agent calls `finish`."""

    store: Store
    capture_id: int
    records: list[dict]
    non_dis: int
    requirement: Requirement
    skill: Skill
    proposed: dict[str, Rule] = field(default_factory=dict)
    trials: dict[tuple[str, int], Verdict] = field(default_factory=dict)
    findings: list[Finding] | None = None
    summary: str = ""
    protocol: Protocol = "dis"


class ToolError(Exception):
    """A readable problem with a tool call. `call_tool` returns it as an error result."""


def _spec(name: str, description: str, properties: dict, required: list[str]) -> ToolSpec:
    return ToolSpec(
        name=name,
        description=description,
        parameters={"type": "object", "properties": properties, "required": required},
    )


TOOL_SPECS: dict[str, ToolSpec] = {
    "list_requirements": _spec(
        "list_requirements",
        "List the target requirement you check, and the skill's other requirements for context.",
        {},
        [],
    ),
    "capture_summary": _spec(
        "capture_summary",
        "Summarize the capture: packet counts, senders, and time range. DIS adds PDU types, exercise IDs, and protocol versions. IPv6 adds next-header counts and the multicast-source count.",
        {},
        [],
    ),
    "query_packets": _spec(
        "query_packets",
        "Return packet records that match all filters. Each row has an index. "
        "The valid fields depend on the capture's protocol; an unknown field returns an error that lists them.",
        {
            "where": {
                "type": "array",
                "description": "Filters that all must match.",
                "items": {
                    "type": "object",
                    "properties": {
                        "field": {"type": "string"},
                        "op": {"type": "string", "enum": list(_OPS)},
                        "value": {"description": "A number or string. For op in, a list."},
                    },
                    "required": ["field", "op", "value"],
                },
            },
            "fields": {"type": "array", "items": {"type": "string"}, "description": "Fields to return."},
            "limit": {"type": "integer", "description": f"Rows to return, 1 to {MAX_ROWS}. Default {DEFAULT_ROWS}."},
        },
        [],
    ),
    "search_spec": _spec(
        "search_spec",
        "Search the protocol's specification for passages that match the words of the query: "
        "the DIS standard for DIS captures, RFC 8200 and RFC 4291 for IPv6 captures.",
        {"query": {"type": "string", "description": "Search words."}},
        ["query"],
    ),
    "propose_rule": _spec(
        "propose_rule",
        "Save a draft rule. The rule cites the requirement you are checking. "
        "Kinds: field, cross_field, uniqueness. Returns rule_id and version.",
        {"rule": rule_json_schema()},
        ["rule"],
    ),
    "trial_run": _spec(
        "trial_run",
        "Run a rule you proposed over the capture. The result is provisional.",
        {"rule_id": {"type": "string", "description": "The rule_id that propose_rule returned."}},
        ["rule_id"],
    ),
    "finish": _spec(
        "finish",
        "End the analysis. Report each rule whose trial failed, with a short explanation. Findings may be empty.",
        {
            "findings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"rule_id": {"type": "string"}, "explanation": {"type": "string"}},
                    "required": ["rule_id", "explanation"],
                },
            },
            "summary": {"type": "string", "description": "One or two sentences."},
        },
        ["findings", "summary"],
    ),
}
assert set(TOOL_SPECS) == set(AGENT_TOOLS)


def tools_for(skill: Skill) -> list[ToolSpec]:
    """Returns the specs of the tools that `skill` allows."""
    return [TOOL_SPECS[name] for name in skill.tools]


def call_tool(ctx: AgentContext, name: str, arguments: dict) -> dict:
    """Runs one tool. Returns `{"error": ...}` for any problem; never raises."""
    try:
        if name not in ctx.skill.tools:
            return {"error": f"tool {name} isn't allowed by skill {ctx.skill.name}"}
        if not isinstance(arguments, dict):
            return {"error": "arguments must be a JSON object"}
        return _HANDLERS[name](ctx, arguments)
    except ToolError as exc:
        return {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - a tool call must never end the run
        return {"error": f"{name} failed: {type(exc).__name__}: {exc}"}


def _list_requirements(ctx: AgentContext, _args: dict) -> dict:
    target = ctx.requirement
    others = set(ctx.skill.covers) - {target.id}
    return {
        "target": {"id": target.id, "title": target.title, "text": target.text},
        "context": [
            {"id": r.id, "title": r.title, "text": r.text} for r in load_requirements(ctx.protocol) if r.id in others
        ],
        "note": f"Check {target.id} only. The context requirements are for reference.",
    }


def _capture_summary(ctx: AgentContext, _args: dict) -> dict:
    records = ctx.records
    senders = Counter(r["src"] for r in records)
    stamps = [r["ts_ns"] for r in records if r["ts_ns"] is not None]
    common = {
        "senders": [{"src": src, "packets": n} for src, n in senders.most_common(MAX_SENDERS)],
        "first_ts_ns": min(stamps, default=None),
        "last_ts_ns": max(stamps, default=None),
    }
    if ctx.protocol == "ipv6":
        return {
            "ipv6_packets": len(records),
            "non_ipv6": ctx.non_dis,
            "next_headers": _counts(records, "next_header"),
            "multicast_sources": sum(1 for r in records if r["src_is_multicast"] == 1),
            **common,
        }
    return {
        "dis_packets": len(records),
        "non_dis": ctx.non_dis,
        "pdu_types": _counts(records, "pdu_type"),
        "exercise_ids": _counts(records, "exercise_id"),
        "protocol_versions": _counts(records, "protocol_version"),
        **common,
    }


def _counts(records: list[dict], name: str) -> dict[str, int]:
    return {str(k): n for k, n in sorted(Counter(r[name] for r in records).items(), key=lambda kv: str(kv[0]))}


def _matches(record: dict, flt: dict) -> bool:
    actual, op, value = record[flt["field"]], flt["op"], flt["value"]
    if actual is None:
        return False
    match op:
        case "eq":
            return actual == value
        case "ne":
            return actual != value
        case "in":
            return actual in value
        case "lt":
            return actual < value
        case _:
            return actual > value


def _parse_filters(raw: Any, fields: dict) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ToolError("where must be a list of {field, op, value} objects")
    for flt in raw:
        if not isinstance(flt, dict) or not {"field", "op", "value"} <= flt.keys():
            raise ToolError("each filter needs field, op, and value")
        if flt["field"] not in fields:
            raise ToolError(f"unknown field {flt['field']!r}; valid fields are {list(fields)}")
        if flt["op"] not in _OPS:
            raise ToolError(f"unknown op {flt['op']!r}; valid ops are {list(_OPS)}")
        if flt["op"] == "in" and not isinstance(flt["value"], list):
            raise ToolError("op in needs a list value")
        if flt["op"] in ("lt", "gt") and isinstance(flt["value"], (list, dict, bool, type(None))):
            raise ToolError(f"op {flt['op']} needs a number or string value")
    return raw


def _query_packets(ctx: AgentContext, args: dict) -> dict:
    known = fields_for(ctx.protocol)
    filters = _parse_filters(args.get("where"), known)
    fields = args.get("fields")
    if fields is not None:
        if not isinstance(fields, list) or not all(isinstance(f, str) for f in fields):
            raise ToolError("fields must be a list of field names")
        unknown = [f for f in fields if f not in known]
        if unknown:
            raise ToolError(f"unknown fields {unknown}; valid fields are {list(known)}")
    limit = args.get("limit", DEFAULT_ROWS)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_ROWS:
        raise ToolError(f"limit must be an integer from 1 to {MAX_ROWS}")
    try:
        matched = [r for r in ctx.records if all(_matches(r, f) for f in filters)]
    except TypeError as exc:
        raise ToolError(f"a filter compares values of different types: {exc}") from exc
    keep = ["index", *[f for f in fields if f != "index"]] if fields else list(known)
    return {"matched": len(matched), "rows": [{k: r[k] for k in keep} for r in matched[:limit]]}


def _search_spec(ctx: AgentContext, args: dict) -> dict:
    query = args.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ToolError("query must be a non-empty string")
    corpus = "ipv6" if ctx.protocol == "ipv6" else "dis"
    excerpts = search(ctx.store, query, 5, corpus)
    if not excerpts and corpus == "dis" and not spec_indexed(ctx.store):
        return {"excerpts": [], "note": NO_SPEC_NOTE}
    if not excerpts and corpus == "ipv6" and not ctx.store.spec_page_count("ipv6"):
        return {"excerpts": [], "note": NO_RFC_NOTE}
    return {"excerpts": [{"page": e.page, "text": e.text} for e in excerpts]}


def _propose_rule(ctx: AgentContext, args: dict) -> dict:
    try:
        rule_args = args.get("rule")
        if isinstance(rule_args, dict):
            rule_args = {**rule_args, "protocol": ctx.protocol}  # the run's capture decides the protocol
        draft = RuleDraft.model_validate(rule_args)
    except ValidationError as exc:
        raise ToolError(f"invalid rule: {exc}") from exc
    if draft.kind not in ctx.skill.rule_kinds:
        raise ToolError(f"rule kind {draft.kind} isn't allowed by skill {ctx.skill.name}; use {ctx.skill.rule_kinds}")
    target = ctx.requirement.id
    if draft.cites and target not in draft.cites:
        raise ToolError(f"This run checks {target}. Propose rules for {target} only.")
    (rule,) = finalize_drafts([draft], ctx.requirement)
    saved = ctx.store.add_rule(rule)
    ctx.proposed[saved.id] = saved
    return {"rule_id": saved.id, "version": saved.version}


def _trial_run(ctx: AgentContext, args: dict) -> dict:
    rule_id = args.get("rule_id")
    rule = ctx.proposed.get(rule_id) if isinstance(rule_id, str) else None
    if rule is None:
        raise ToolError(f"rule {rule_id!r} wasn't proposed in this run; call propose_rule first")
    # The store keeps the draft. A trial needs an approved copy that nothing stores.
    (verdict,) = evaluate([rule.model_copy(update={"status": "approved"})], ctx.records, ctx.protocol)
    ctx.trials[(rule.id, rule.version)] = verdict
    return {
        "provisional": True,
        "outcome": verdict.outcome,
        "checked": verdict.checked,
        "failed": verdict.failed,
        "packets": verdict.packets[:MAX_TRIAL_PACKETS],
        "detail": verdict.detail,
    }


def _finish(ctx: AgentContext, args: dict) -> dict:
    items = args.get("findings")
    summary = args.get("summary", "")
    if not isinstance(items, list):
        raise ToolError("findings must be a list of {rule_id, explanation} objects")
    if not isinstance(summary, str):
        raise ToolError("summary must be a string")
    findings: list[Finding] = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("rule_id"), str):
            raise ToolError("each finding needs a rule_id string and an explanation")
        explanation = item.get("explanation", "")
        if not isinstance(explanation, str):
            raise ToolError("explanation must be a string")
        rule = ctx.proposed.get(item["rule_id"])
        if rule is None:
            raise ToolError(f"rule {item['rule_id']!r} wasn't proposed in this run")
        verdict = ctx.trials.get((rule.id, rule.version))
        if verdict is None or verdict.outcome != "fail":
            raise ToolError(f"rule {rule.id} has no failing trial; call trial_run first, and report only failures")
        findings.append(
            Finding(
                requirement=ctx.requirement.id,
                packets=verdict.packets,
                note=explanation,
                rule_id=rule.id,
                rule_version=rule.version,
            )
        )
    ctx.findings, ctx.summary = findings, summary
    return {"accepted": len(findings)}


_HANDLERS = {
    "list_requirements": _list_requirements,
    "capture_summary": _capture_summary,
    "query_packets": _query_packets,
    "search_spec": _search_spec,
    "propose_rule": _propose_rule,
    "trial_run": _trial_run,
    "finish": _finish,
}
