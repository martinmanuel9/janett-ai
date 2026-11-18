"""The pre-planning phase: Monitoring, RAG Knowledge, and BAU brief the controller before it plans (D72, R21).

**Monitoring** summarizes the capture, **RAG Knowledge** retrieves spec passages and standard requirements, and
**BAU** states what compliant and noncompliant packets look like. Each part is optional: a failure records a
`component_error` step and the phase goes on without that part.
"""

import json
from collections.abc import Callable

from janett_ai.core.agent.loop import PROTOCOL_NAMES
from janett_ai.core.agent.tools import AgentContext, call_tool
from janett_ai.core.provider import ChatProvider
from janett_ai.core.search import STANDARD_PROTOCOL, search_passages, search_standard

PASSAGES = 5
STANDARD_ROWS = 5
# At 4 characters per token: 2,000 tokens of evidence and 400 of expectation (R21).
EVIDENCE_CHARS = 8000
EXPECTATION_CHARS = 1600
NO_EXPECTATION = "The model gave no expectation."
BRIEF_HEADING = "Brief from Monitoring, RAG Knowledge, and BAU:"

EXPECT_SYSTEM = """You are the Behavioral Analysis Unit (BAU) of a {protocol} conformance check.
You haven't seen any rule or verdict yet. You state what you expect to see in the capture, so the controller
can plan rules from it. Answer in plain text, in at most 300 words."""

EXPECT_PROMPT = """Requirement {id}: {title}
{text}

Capture summary:
{summary}

Retrieved evidence:
{evidence}

Describe what a compliant packet looks like for this requirement, and what a noncompliant packet looks like.
Name the record fields that show the difference. Cite the evidence by the ID in brackets, such as [p1#1]."""

Record = Callable[[str, dict], None]


def _describe(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _evidence(ctx: AgentContext) -> list[dict]:
    """Retrieves passages and standard requirements for the requirement, deduplicated and cut to `EVIDENCE_CHARS`.

    Only a DIS run gets standard requirements, since they are DIS requirements. Each item has `id`, `source` (`spec`
    or `standard`), and `text`. The total length of the texts stays within
    `EVIDENCE_CHARS`; the item that crosses the limit is shortened, and later items are left out.
    """
    req = ctx.requirement
    query = f"{req.title} {req.text}"
    found = [
        {"id": c.chunk_id, "source": "spec", "text": " ".join(c.text.split())}
        for c in search_passages(ctx.store, ctx.embedder, query, ctx.corpus, PASSAGES)
    ]
    if ctx.protocol == STANDARD_PROTOCOL:
        found += [
            {"id": r["requirement_id"], "source": "standard", "text": " ".join(str(r["text"]).split())}
            for r in search_standard(ctx.store, ctx.embedder, query, k=STANDARD_ROWS)
        ]
    items: list[dict] = []
    ids: set[str] = set()
    texts: set[str] = set()
    left = EVIDENCE_CHARS
    for item in found:
        if item["id"] in ids or item["text"] in texts:
            continue
        if left <= 1:
            break
        ids.add(item["id"])
        texts.add(item["text"])
        text = _cut(item["text"], left)
        items.append({**item, "text": text})
        left -= len(text)
    return items


def pre_plan(
    model: ChatProvider,
    ctx: AgentContext,
    record: Record,
    halted: Callable[[], str | None],
    think: bool,
) -> str | None:
    """Runs Monitoring, RAG Knowledge, and BAU, in that order, and returns the brief for Planning.

    Each part records `component_start`, its step, and `component_end`, or `component_error` when it fails. The
    brief holds the capture summary, the evidence IDs, and the expectation. Returns None when no part succeeded.
    Checks `halted()` before each part, and returns what it has when the run halts.
    """
    summary: dict | None = None
    evidence: list[dict] | None = None
    expectation: str | None = None

    def monitoring() -> None:
        nonlocal summary
        result = call_tool(ctx, "capture_summary", {})
        record("tool", {"name": "capture_summary", "arguments": {}, "result": result})
        if "error" in result:
            raise RuntimeError(str(result["error"]))
        summary = result

    def rag() -> None:
        nonlocal evidence
        items = _evidence(ctx)
        record("evidence", {"items": items})
        evidence = items

    def bau() -> None:
        nonlocal expectation
        req = ctx.requirement
        listed = "\n".join(f"[{e['id']}] {e['text']}" for e in evidence or [])
        prompt = EXPECT_PROMPT.format(
            id=req.id,
            title=req.title,
            text=req.text,
            summary=json.dumps(summary) if summary is not None else "(Monitoring found no summary.)",
            evidence=listed or "(RAG Knowledge found no evidence, so there's nothing to cite.)",
        )
        system = EXPECT_SYSTEM.format(protocol=PROTOCOL_NAMES[ctx.protocol])
        turn = model.chat(system, [{"role": "user", "content": prompt}], [], think)
        text = (turn.text or "").strip()
        if not text:
            raise ValueError(NO_EXPECTATION)
        expectation = _cut(text, EXPECTATION_CHARS)
        record("expectation", {"text": expectation, "thinking": turn.thinking})

    for component, part in (("monitoring", monitoring), ("rag", rag), ("bau", bau)):
        if halted() is not None:
            break
        record("component_start", {"component": component})
        try:
            part()
        except Exception as exc:  # noqa: BLE001 - a failed part costs the brief that part, never the run (R21)
            record("component_error", {"component": component, "message": _describe(exc)})
        else:
            record("component_end", {"component": component})
    return _brief(summary, evidence, expectation)


def _brief(summary: dict | None, evidence: list[dict] | None, expectation: str | None) -> str | None:
    if summary is None and evidence is None and expectation is None:
        return None
    lines = [BRIEF_HEADING]
    if summary is not None:
        lines.append(f"- Monitoring, capture summary: {json.dumps(summary)}")
    if evidence is not None:
        ids = ", ".join(e["id"] for e in evidence) or "none"
        lines.append(f"- RAG Knowledge, evidence found: {ids}.")
    if expectation is not None:
        lines.append(f"- BAU, what to expect:\n{expectation}")
    return "\n".join(lines)
