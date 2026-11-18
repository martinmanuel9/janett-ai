"""The agent loop: chat with the model, run its tool calls, and stop at `finish` or a limit."""

import json
import time
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel

from janett_ai.core.agent.tools import AgentContext, call_tool, tools_for
from janett_ai.core.provider import ChatProvider, ProviderError
from janett_ai.core.records import fields_for
from janett_ai.core.score import Finding
from janett_ai.core.search import STANDARD_PROTOCOL, related_standard

MAX_STEPS = 25
TIME_LIMIT_S = 300
START_MESSAGE = "Start. Check the capture against the target requirement."
NUDGE_MESSAGE = "Call a tool, or call finish to end the run."
RELATED_HEADING = "Related standard requirements (reference only; search_requirements finds more):"
RELATED_LIMIT = 2000
BAD_ARGUMENTS = {"error": "arguments must be a JSON object"}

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
    return (
        f"{PREAMBLE.format(protocol=PROTOCOL_NAMES[ctx.protocol])}\n\n{ctx.skill.body}\n\n"
        f"Target requirement {req.id}: {req.title}\n{req.text}\n\n"
        f"Record fields:\n{fields}"
    )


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

    def stopped(reason: str) -> AgentResult:
        return AgentResult(status="stopped", findings=ctx.findings or [], summary=ctx.summary, error=reason)

    for _ in range(max_steps):
        if stop_requested():
            return stopped("stopped by the user")
        if clock() - start > time_limit_s:
            return stopped("time limit reached")
        try:
            turn = provider.chat(system, messages, tools, think)
        except ProviderError as e:
            record("error", {"message": str(e)})
            return AgentResult(status="failed", error=str(e))
        parsed = [(c, _parse_arguments(c.arguments)) for c in turn.tool_calls]
        calls = [{"id": c.id, "name": c.name, "arguments": a if a is not None else {}} for c, a in parsed]
        record("model", {"text": turn.text, "thinking": turn.thinking, "tool_calls": calls})
        messages.append({"role": "assistant", "content": turn.text, "tool_calls": calls})
        if not turn.tool_calls:
            messages.append({"role": "user", "content": NUDGE_MESSAGE})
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
            messages.append({"role": "tool", "tool_call_id": c.id, "name": c.name, "content": json.dumps(result)})
        if ctx.findings is not None:
            return AgentResult(status="done", findings=ctx.findings, summary=ctx.summary)
    return stopped(f"step limit reached ({max_steps} steps)")
