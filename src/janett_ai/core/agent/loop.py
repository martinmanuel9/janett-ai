"""The agent loop: chat with the model, run its tool calls, and stop at `finish` or a limit."""

import json
import time
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel

from janett_ai.core.agent.tools import AgentContext, call_tool, styled, tools_for, unreported_failures
from janett_ai.core.provider import BAD_TOOL_CALL_TEXT, ChatProvider, ProviderError
from janett_ai.core.records import fields_for
from janett_ai.core.score import Finding
from janett_ai.core.search import STANDARD_PROTOCOL, related_standard

MAX_STEPS = 25
TIME_LIMIT_S = 300
START_MESSAGE = "Start. Check the capture against the target requirement."
NUDGE_MESSAGE = "Call a tool, or call finish to end the run."
# A turn with no tool call and no text gets one reminder; this many in a row stop the run (D84).
EMPTY_LIMIT = 2
NO_TOOL_CALLS = "The model stopped calling tools."
BAD_JSON_MESSAGE = (
    "Your last tool call wasn't valid JSON, so it didn't run. Try again with one tool call, short strings, and no "
    "quotation marks inside a string."
)
STOPPED_SUMMARY = "The run stopped before finish. Rules whose trial failed are kept as inconclusive findings."
RELATED_HEADING = "Related standard requirements (reference only; search_requirements finds more):"
RELATED_LIMIT = 2000
BAD_ARGUMENTS = {"error": "arguments must be a JSON object"}
# The context budget (D79). Ornith's window is 8,192 tokens, about 32,000 characters at 4 per token. The tool
# definitions, the system prompt, and the start message with its brief take about 20,000; the history gets 8,000,
# which leaves about 1,000 tokens for the reply.
HISTORY_CHARS = 8000
# A larger window gives the history what's left after the same fixed parts, at 4 characters per token, up to a cap
# that keeps each turn's prompt, and so its latency, bounded.
WINDOW_TOKENS = 8192
FIXED_CHARS = 24000
LARGE_HISTORY_CHARS = 60000
TOOL_RESULT_CHARS = 1500
# Search results hold passages to quote, so they get more room and lose whole passages rather than text.
SEARCH_RESULT_CHARS = 3000
SEARCH_TOOLS = ("search_spec", "search_requirements")
KEEP_RECENT = 2  # the latest tool results always stay whole
SMALL_RESULT = 300  # results this short (rule IDs, trial outcomes) carry the run's state and are never trimmed
TEXT_CHARS = 300
TRIMMED = '{{"trimmed": "This {name} result was removed to fit the context window."}}'

PROTOCOL_NAMES = {"dis": "DIS", "ipv6": "IPv6"}

PREAMBLE = """You are a {protocol} conformance analyst.
Work only on the target requirement.
The target requirement's own text wins over the standard's wording: check every condition it states, with its exact
values.
Use the tools, and never guess packet numbers.
Every finding must name a rule you trial-ran that failed.
Call `finish` when you're done, even when you found nothing."""


class AgentResult(BaseModel):
    status: Literal["done", "failed", "stopped"]
    findings: list[Finding] = []
    summary: str = ""
    error: str | None = None


def first_message(ctx: AgentContext) -> str:
    """Returns the start message, with up to five related standard requirements when the store has vectors for them.

    Only a DIS run gets the section, since the standard requirements are DIS requirements. The section holds at most
    `RELATED_LIMIT` characters.
    """
    if ctx.protocol != STANDARD_PROTOCOL:
        return START_MESSAGE
    rows = related_standard(ctx.store, ctx.embedder, ctx.requirement, 5)
    if not rows:
        return START_MESSAGE
    lines = [f"- {r['requirement_id']} (revision {r['revision']}), {r['level']}: {r['text']}" for r in rows]
    section = "\n".join([RELATED_HEADING, *lines])
    if len(section) > RELATED_LIMIT:
        section = section[: RELATED_LIMIT - 1].rstrip() + "…"
    return f"{START_MESSAGE}\n\n{section}"


def system_prompt(ctx: AgentContext) -> str:
    req = ctx.requirement
    fields = "\n".join(f"- {name} ({info.type}): {info.description}" for name, info in fields_for(ctx.protocol).items())
    return styled(
        f"{PREAMBLE.format(protocol=PROTOCOL_NAMES[ctx.protocol])}\n\n{ctx.skill.body}\n\n"
        f"Target requirement {req.id}: {req.title}\n{req.text}\n\n"
        f"Record fields:\n{fields}",
        ctx,
    )


def _size(message: dict) -> int:
    calls = message.get("tool_calls")
    return len(message.get("content") or "") + (len(json.dumps(calls)) if calls else 0)


def _shrink(value: object, strings: int | None, items: int) -> object:
    if isinstance(value, str) and strings is not None:
        # Cut at a word boundary without an ellipsis, so any quote taken from the cut text is still exact.
        return value if len(value) <= strings else value[:strings].rsplit(" ", 1)[0]
    if isinstance(value, list):
        return [_shrink(v, strings, items) for v in value[:items]]
    if isinstance(value, dict):
        return {k: _shrink(v, strings, items) for k, v in value.items()}
    return value


# Lists lose items first, with every text whole; only then are texts cut.
_STEPS = ((None, 20), (None, 10), (None, 5), (None, 3), (None, 2), (None, 1), (600, 1), (300, 1), (120, 1))


def tool_content(result: dict, name: str = "") -> str:
    """Returns a tool result as the JSON the model sees, within its limit when it can be shortened.

    The limit is `SEARCH_RESULT_CHARS` for the search tools and `TOOL_RESULT_CHARS` for the others. A longer result
    keeps its keys and loses list items, then text, until it fits, and a `cut` key says so. Cutting whole items
    first keeps each passage quotable. The JSON stays valid, and a cut text ends at a word boundary.
    """
    limit = SEARCH_RESULT_CHARS if name in SEARCH_TOOLS else TOOL_RESULT_CHARS
    text = json.dumps(result)
    if len(text) <= limit:
        return text
    note = {"cut": f"Shortened to fit {limit} characters: later items, or the ends of long texts, are left out."}
    for strings, items in _STEPS:
        shorter = json.dumps({**_shrink(result, strings, items), **note})
        if len(shorter) <= limit:
            return shorter
    return shorter


def history_budget(provider: object) -> int:
    """Returns the history budget in characters for `provider`'s context window (`context_tokens`, default 8,192)."""
    tokens = getattr(provider, "context_tokens", WINDOW_TOKENS)
    if not isinstance(tokens, int) or tokens <= WINDOW_TOKENS:
        return HISTORY_CHARS
    return min(LARGE_HISTORY_CHARS, tokens * 4 - FIXED_CHARS)


def fit_history(messages: list[dict], budget: int = HISTORY_CHARS) -> tuple[list[dict], int]:
    """Returns the messages to send, within `budget` characters after the start message, and how many it trimmed.

    The start message, which holds the brief and the clause checklist, always stays. While the rest is over budget,
    the oldest large tool results become a one-line stub, then the oldest assistant texts are cut to `TEXT_CHARS`.
    The latest `KEEP_RECENT` tool results and the small results that hold rule IDs and trial outcomes stay whole.
    """
    head, rest = messages[:1], [dict(m) for m in messages[1:]]
    total = sum(_size(m) for m in rest)
    trimmed = 0
    tools = [i for i, m in enumerate(rest) if m["role"] == "tool"]
    for i in tools[: max(len(tools) - KEEP_RECENT, 0)]:
        if total <= budget:
            break
        if len(rest[i]["content"]) <= SMALL_RESULT:
            continue
        stub = TRIMMED.format(name=rest[i].get("name", "tool"))
        total -= len(rest[i]["content"]) - len(stub)
        rest[i]["content"] = stub
        trimmed += 1
    for m in rest[:-1]:
        if total <= budget:
            break
        text = m.get("content") or ""
        if m["role"] == "assistant" and len(text) > TEXT_CHARS:
            m["content"] = text[: TEXT_CHARS - 1] + "…"
            total -= len(text) - len(m["content"])
            trimmed += 1
    return head + rest, trimmed


def _parse_arguments(raw: dict | str) -> dict | None:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return None
    return raw if isinstance(raw, dict) else None


def _policy_check(result: dict) -> dict:
    """Returns the Policies step for a `propose_rule` result: `propose_rule`'s own checks are the gate."""
    if "error" in result:
        return {"rule_id": None, "passed": False, "problems": [str(result["error"])]}
    return {"rule_id": result.get("rule_id"), "passed": True, "problems": []}


def run_agent(
    provider: ChatProvider,
    ctx: AgentContext,
    record: Callable[[str, dict], None],
    stop_requested: Callable[[], bool] = lambda: False,
    max_steps: int = MAX_STEPS,
    time_limit_s: float = TIME_LIMIT_S,
    think: bool = False,
    clock: Callable[[], float] = time.monotonic,
    start_message: str = START_MESSAGE,
) -> AgentResult:
    system = system_prompt(ctx)
    tools = tools_for(ctx.skill, ctx.protocol)
    messages: list[dict] = [{"role": "user", "content": start_message}]
    start = clock()
    budget = history_budget(provider)
    empty = 0

    def stopped(reason: str) -> AgentResult:
        if ctx.findings is None and ctx.clauses:
            # A checklist round never drops a failing rule, even when it stops before finish (D78).
            kept = unreported_failures(ctx, [], set())
            if kept:
                ctx.findings, ctx.summary = kept, STOPPED_SUMMARY
        return AgentResult(status="stopped", findings=ctx.findings or [], summary=ctx.summary, error=reason)

    for _ in range(max_steps):
        if stop_requested():
            return stopped("stopped by the user")
        if clock() - start > time_limit_s:
            return stopped("time limit reached")
        try:
            sent, trimmed = fit_history(messages, budget)
            turn = provider.chat(system, sent, tools, think)
        except ProviderError as e:
            record("error", {"message": str(e)})
            return AgentResult(status="failed", error=str(e))
        parsed = [(c, _parse_arguments(c.arguments)) for c in turn.tool_calls]
        calls = [{"id": c.id, "name": c.name, "arguments": a if a is not None else {}} for c, a in parsed]
        step = {"text": turn.text, "thinking": turn.thinking, "tool_calls": calls}
        record("model", {**step, "trimmed": trimmed} if trimmed else step)
        messages.append({"role": "assistant", "content": turn.text, "tool_calls": calls})
        empty = 0 if turn.tool_calls or turn.text.strip() else empty + 1
        if empty >= EMPTY_LIMIT:
            return stopped(NO_TOOL_CALLS)
        if not turn.tool_calls:
            nudge = BAD_JSON_MESSAGE if turn.text == BAD_TOOL_CALL_TEXT else NUDGE_MESSAGE
            messages.append({"role": "user", "content": nudge})
            continue
        for c, args in parsed:
            if c.name == "trial_run":
                record("component_start", {"component": "execution"})
            result = BAD_ARGUMENTS if args is None else call_tool(ctx, c.name, args)
            record("tool", {"name": c.name, "arguments": args if args is not None else c.arguments, "result": result})
            if c.name == "trial_run":
                record("component_end", {"component": "execution"})
            if c.name == "propose_rule":
                record("policy_check", _policy_check(result))
            messages.append(
                {"role": "tool", "tool_call_id": c.id, "name": c.name, "content": tool_content(result, c.name)}
            )
        if ctx.findings is not None:
            return AgentResult(status="done", findings=ctx.findings, summary=ctx.summary)
    return stopped(f"step limit reached ({max_steps} steps)")
