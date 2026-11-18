"""Tools that the agent calls. Each tool returns a dict and never raises.

Only `propose_rule` writes to the database, and only drafts. Trial results are
provisional: they live in the context and are never stored as verdicts.
"""

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from janett_ai.core.citations import UNINDEXED, Citation, cite_chunk, page_label, rule_citations
from janett_ai.core.drafting import finalize_drafts
from janett_ai.core.embeddings import Embedder
from janett_ai.core.provider import ToolSpec
from janett_ai.core.records import Protocol, fields_for
from janett_ai.core.requirements import Requirement, load_requirements
from janett_ai.core.rules.evaluate import evaluate
from janett_ai.core.rules.model import Rule, RuleDraft, Verdict, rule_json_schema
from janett_ai.core.score import Finding
from janett_ai.core.search import STANDARD_PROTOCOL, search_passages, search_standard
from janett_ai.core.skills import AGENT_TOOLS, PLATFORM_TOOLS, Skill
from janett_ai.core.store import Store

# Prose limits for `finish` (D86). Longer text is cut at a sentence end.
SUMMARY_CHARS = 400
FINDING_CHARS = 300
_SENTENCE_END = re.compile(r"[.!?](?=\s)")

MAX_ROWS = 50
DEFAULT_ROWS = 20
MAX_SENDERS = 20
MAX_TRIAL_PACKETS = 50
NO_SPEC_NOTE = "The DIS standard isn't mounted, so there's nothing to search."
NO_RFC_NOTE = "The IPv6 RFCs aren't indexed yet, so there's nothing to search."
NO_SOURCE = "The rule cites no source."
SEARCH_RESULTS = 5
MAX_REQUIREMENT_RESULTS = 10
NO_STANDARD_NOTE = "No standard requirements are imported, so there is nothing to search."
UNREPORTED = "This rule's trial failed, but Planning didn't report it."
_OPS = ("eq", "ne", "lt", "gt", "in")


@dataclass
class AgentContext:
    """The state of one agent run. `findings` stays None until the agent calls `finish`.

    `clauses` is BAU's clause checklist for the round (D77). While it is set, `finish` needs an entry for each clause.

    `embedder` lets `search_spec` match meaning as well as keywords. Without it, search uses keywords only.

    `style` is the body of the approved style skill, which joins every role's system prompt (D85).
    """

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
    embedder: Embedder | None = None
    clauses: list[str] | None = None
    style: str = ""

    @property
    def corpus(self) -> str:
        """The specification corpus of the run's protocol."""
        return "ipv6" if self.protocol == "ipv6" else "dis"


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
        "Search the protocol's specification for passages that match the query: "
        "the DIS standard for DIS captures, RFC 8200 and RFC 4291 for IPv6 captures. "
        "Each passage has a chunk_id to cite in propose_rule, a source label, and its text.",
        {"query": {"type": "string", "description": "Search words."}},
        ["query"],
    ),
    "search_requirements": _spec(
        "search_requirements",
        "Search the standard requirements imported for reference, by words or by meaning. "
        "Each result has a requirement_id, revision, level, status, context, and text. "
        "They are reference material: you can't check one on its own.",
        {
            "query": {"type": "string", "description": "Search words."},
            "k": {"type": "integer", "description": f"Results to return, 1 to {MAX_REQUIREMENT_RESULTS}. Default 5."},
        },
        ["query"],
    ),
    "propose_rule": _spec(
        "propose_rule",
        "Save a draft rule. The rule cites the requirement you are checking. "
        "Kinds: field, cross_field, uniqueness. Returns rule_id and version. "
        "Back the rule with citations: each names a chunk_id from search_spec and an exact quote from that passage. "
        "When the specification is indexed, at least one citation must check out.",
        {
            "rule": rule_json_schema(),
            "citations": {
                "type": "array",
                "description": "Passages that state the requirement the rule checks.",
                "items": {
                    "type": "object",
                    "properties": {
                        "chunk_id": {"type": "string", "description": "A chunk_id that search_spec returned."},
                        "quote": {"type": "string", "description": "Words copied exactly from that passage."},
                    },
                    "required": ["chunk_id", "quote"],
                },
            },
        },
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
                    "properties": {
                        "rule_id": {"type": "string"},
                        "explanation": {"type": "string", "maxLength": FINDING_CHARS},
                    },
                    "required": ["rule_id", "explanation"],
                },
            },
            "summary": {
                "type": "string",
                "maxLength": SUMMARY_CHARS,
                "description": f"One or two sentences, at most {SUMMARY_CHARS} characters.",
            },
            "clauses": {
                "type": "array",
                "description": "When the brief has a clause checklist: one entry per clause. Give the rule_id of "
                "a rule you trial-ran for it, or a reason it can't be checked.",
                "items": {
                    "type": "object",
                    "properties": {
                        "clause": {"type": "string", "description": "The clause label, such as C1."},
                        "rule_id": {"type": "string", "description": "A rule you trial-ran for the clause."},
                        "reason": {
                            "type": "string",
                            "description": "Why no rule can check the clause, in at most 150 characters.",
                        },
                    },
                    "required": ["clause"],
                },
            },
        },
        ["findings", "summary"],
    ),
}
assert set(TOOL_SPECS) == set(AGENT_TOOLS) | set(PLATFORM_TOOLS)


def tools_for(skill: Skill, protocol: Protocol) -> list[ToolSpec]:
    """Returns the specs of the tools a `protocol` run with `skill` is offered. See `effective_tools`."""
    return [TOOL_SPECS[name] for name in effective_tools(skill, protocol)]


def effective_tools(skill: Skill, protocol: Protocol) -> list[str]:
    """Returns the names of the tools a `protocol` run with `skill` is offered: the skill's tools, then the platform
    tools.

    The platform tool `search_requirements` searches the DIS standard requirements, so only a DIS run gets it.
    """
    platform = [*PLATFORM_TOOLS] if protocol == STANDARD_PROTOCOL else []
    return [*skill.tools, *platform]


def call_tool(ctx: AgentContext, name: str, arguments: dict) -> dict:
    """Runs one tool. Returns `{"error": ...}` for any problem; never raises."""
    try:
        if name in PLATFORM_TOOLS and name not in effective_tools(ctx.skill, ctx.protocol):
            return {"error": f"tool {name} is for DIS runs only"}
        if name not in effective_tools(ctx.skill, ctx.protocol):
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
    corpus = ctx.corpus
    passages = search_passages(ctx.store, ctx.embedder, query, corpus, SEARCH_RESULTS)
    if not passages and not ctx.store.chunk_count(corpus):
        return {"passages": [], "note": NO_RFC_NOTE if corpus == "ipv6" else NO_SPEC_NOTE}
    return {
        "passages": [{"chunk_id": p.chunk_id, "source": page_label(corpus, p.page), "text": p.text} for p in passages]
    }


def _search_requirements(ctx: AgentContext, args: dict) -> dict:
    query = args.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ToolError("query must be a non-empty string")
    k = args.get("k", SEARCH_RESULTS)
    if isinstance(k, bool) or not isinstance(k, int) or k < 1:
        raise ToolError(f"k must be an integer from 1 to {MAX_REQUIREMENT_RESULTS}")
    rows = search_standard(ctx.store, ctx.embedder, query, k=min(k, MAX_REQUIREMENT_RESULTS))
    if not rows and not ctx.store.chunk_count("standard"):
        return {"requirements": [], "note": NO_STANDARD_NOTE}
    return {"requirements": rows}


def _parse_citations(raw: Any) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(
        isinstance(c, dict) and isinstance(c.get("chunk_id"), str) and isinstance(c.get("quote"), str) for c in raw
    ):
        raise ToolError("citations must be a list of {chunk_id, quote} objects with string values")
    return raw


def _checked_citations(ctx: AgentContext, raw: Any) -> list[Citation]:
    """Checks each cited quote against its passage and returns the citations to store.

    While the corpus has passages, at least one citation must check out, and only those that do are kept.
    Without passages nothing can be checked, so every well-formed citation is kept as unverified.
    """
    corpus = ctx.corpus
    results = [cite_chunk(ctx.store, corpus, c["chunk_id"], c["quote"]) for c in _parse_citations(raw)]
    if ctx.store.chunk_count(corpus):
        if not results:
            raise ToolError(
                "The rule needs a citation: cite a chunk_id from search_spec and a quote copied exactly from it."
            )
        if not any(r.status == "verified" for r in results):
            failures = "; ".join(f"{r.chunk_id}: {r.reason}" for r in results)
            raise ToolError(f"No citation checks out. {failures}")
    keep = "verified" if ctx.store.chunk_count(corpus) else "unverified"
    return [Citation(corpus=corpus, page=r.page, quote=r.quote) for r in results if r.status == keep]


def _propose_rule(ctx: AgentContext, args: dict) -> dict:
    raw = args.get("rule")
    if isinstance(raw, dict):
        if raw.get("citations"):
            raise ToolError("Pass citations beside the rule, in the citations argument, not inside the rule.")
        raw = {k: v for k, v in raw.items() if k != "citations"}
    try:
        draft = RuleDraft.for_protocol(raw, ctx.protocol)  # the run's capture decides the protocol
    except ValidationError as exc:
        raise ToolError(f"invalid rule: {exc}") from exc
    if draft.kind not in ctx.skill.rule_kinds:
        raise ToolError(f"rule kind {draft.kind} isn't allowed by skill {ctx.skill.name}; use {ctx.skill.rule_kinds}")
    target = ctx.requirement.id
    if draft.cites and target not in draft.cites:
        raise ToolError(
            f'This run checks {target}, so set cites to ["{target}"]. '
            "cites lists requirement IDs; put passage chunk_ids in the citations argument."
        )
    draft = draft.model_copy(update={"citations": _checked_citations(ctx, args.get("citations"))})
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
        "not_evaluated": verdict.not_evaluated,
        "packets": verdict.packets[:MAX_TRIAL_PACKETS],
        "detail": verdict.detail,
    }


def styled(system: str, ctx: AgentContext) -> str:
    """Returns `system` with the run's style skill after it, when the run has one (D85)."""
    return f"{system}\n\n{ctx.style}" if ctx.style else system


def fit_prose(text: str, limit: int) -> str:
    """Cuts prose to at most `limit` characters, at the last sentence end that fits, else at a word, with "…" (D86).

    Only prose goes through here. Quotes are never cut, because they must match their source exactly.
    """
    text = text.strip()
    if len(text) <= limit:
        return text
    ends = [m.end() for m in _SENTENCE_END.finditer(text[: limit + 1])]
    if ends:
        return text[: ends[-1]]
    head = text[: limit - 1]
    if text[limit - 1] != " ":  # the cut falls inside a word, so drop that word
        head = head.rsplit(" ", 1)[0]
    return head.rstrip(" ,;:") + "…"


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
        status, reason = _finding_status(ctx, rule)
        findings.append(
            Finding(
                requirement=ctx.requirement.id,
                packets=verdict.packets,
                note=fit_prose(explanation, FINDING_CHARS),
                rule_id=rule.id,
                rule_version=rule.version,
                status=status,
                reason=reason,
            )
        )
    summary = fit_prose(summary, SUMMARY_CHARS)
    checked = _check_clauses(ctx, args.get("clauses"))
    if checked is None:
        ctx.findings, ctx.summary = findings, summary
        return {"accepted": len(findings)}
    covered, entries = checked
    added = unreported_failures(ctx, entries, {f.rule_id for f in findings})
    ctx.findings, ctx.summary = findings + added, summary
    result = {"accepted": len(findings), "clauses": covered}
    return {**result, "inconclusive": len(added)} if added else result


def unreported_failures(ctx: AgentContext, entries: list[dict], reported: set[str | None]) -> list[Finding]:
    """Returns an inconclusive finding for each rule whose latest trial failed but that `finish` didn't report (D78).

    Only a round with a clause checklist gets them. The finding keeps the rule's failing packets. When a clause entry
    names the rule, the finding also keeps the reason the model gave there, so a reviewer decides.
    """
    reasons = {
        e["rule_id"]: e["reason"].strip()
        for e in entries
        if isinstance(e.get("rule_id"), str) and isinstance(e.get("reason"), str)
    }
    added: list[Finding] = []
    for rule in ctx.proposed.values():
        verdict = ctx.trials.get((rule.id, rule.version))
        if rule.id in reported or verdict is None or verdict.outcome != "fail" or not verdict.packets:
            continue
        why = reasons.get(rule.id, "")
        added.append(
            Finding(
                requirement=ctx.requirement.id,
                packets=verdict.packets,
                note=why,
                rule_id=rule.id,
                rule_version=rule.version,
                status="inconclusive",
                reason=f"{UNREPORTED} {why}".strip(),
            )
        )
    return added


def _check_clauses(ctx: AgentContext, raw: Any) -> tuple[int, list[dict]] | None:
    """Checks that `finish` covers every clause of the checklist (D77).

    A clause is covered by a rule proposed and trial-run in this run, or by a reason it can't be checked. Raises a
    `ToolError` that names each uncovered clause. Returns how many clauses there are and the entries that cover them,
    or None when the round has no checklist.
    """
    if not ctx.clauses:
        return None
    labels = {f"C{i}": text for i, text in enumerate(ctx.clauses, 1)}
    entries = raw if isinstance(raw, list) else []
    covered: set[str] = set()
    accepted: list[dict] = []
    problems: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("clause"), str):
            raise ToolError("each clauses entry needs a clause label, such as C1")
        label = entry["clause"].strip().upper()
        if label not in labels:
            raise ToolError(f"there's no clause {entry['clause']!r}; the clauses are {', '.join(labels)}")
        rule_id, reason = entry.get("rule_id"), entry.get("reason")
        if isinstance(rule_id, str) and rule_id:
            rule = ctx.proposed.get(rule_id)
            if rule is None or (rule.id, rule.version) not in ctx.trials:
                problems.append(f"{label}: rule {rule_id!r} wasn't proposed and trial-run in this run")
                continue
            covered.add(label)
            accepted.append(entry)
        elif isinstance(reason, str) and reason.strip():
            covered.add(label)
            accepted.append(entry)
        else:
            problems.append(f"{label}: give a rule_id you trial-ran or a reason it can't be checked")
    missing = [f"{label} ({text})" for label, text in labels.items() if label not in covered]
    if missing:
        detail = f" {'; '.join(problems)}." if problems else ""
        raise ToolError(
            f"Cover every clause before you finish. Not covered: {'; '.join(missing)}.{detail} "
            "Propose and trial-run a rule for each, or give a reason it can't be checked."
        )
    return len(labels), accepted


def _finding_status(ctx: AgentContext, rule: Rule) -> tuple[str, str]:
    """Confirms a finding when one of its rule's citations checks out. Otherwise it's inconclusive, with a reason."""
    resolved = rule_citations(ctx.store, rule)
    if any(r.status == "verified" for r in resolved):
        return "confirmed", ""
    if not ctx.store.chunk_count(ctx.corpus):
        return "inconclusive", UNINDEXED[ctx.corpus]
    return "inconclusive", resolved[0].reason if resolved else NO_SOURCE


_HANDLERS = {
    "list_requirements": _list_requirements,
    "capture_summary": _capture_summary,
    "query_packets": _query_packets,
    "search_spec": _search_spec,
    "search_requirements": _search_requirements,
    "propose_rule": _propose_rule,
    "trial_run": _trial_run,
    "finish": _finish,
}
