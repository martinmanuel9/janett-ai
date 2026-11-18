"""A deterministic chat provider for demos and browser tests. It needs no model.

`ScriptedChat` replays one happy path for any DIS or IPv6 requirement: search the spec, propose a rule that catches the
requirement's hello world fault and cites the first passage found, trial-run it, and finish. It reads the target requirement from the system prompt and the earlier tool
results from the messages, so one instance can serve many runs.

When offered the observer, critic, or decision tool, it agrees with the verdict and cites the first passage listed in the
prompt, upholds the observation, or accepts the findings. When offered no tools, which is BAU's expectation turn, it
states a fixed expectation that cites the first evidence ID in the prompt.
"""

import json
import os
import re
import time

from janett_ai.core.provider import ChatTurn, ProviderError, ToolCall, ToolSpec
from janett_ai.core.rules.model import load_seed_rules

DELAY_ENV = "JANETT_SCRIPTED_DELAY_S"
_TARGET = re.compile(r"^Target requirement (\S+):", re.MULTILINE)
_PASSAGE = re.compile(r"^\[([^\]]+)\] (.+)$", re.MULTILINE)
EXPECTATION = "A compliant packet carries the values the requirement asks for; a noncompliant packet breaks them."

# UC1.5 has no seed rule. Its skill's hint checks that each entity keeps one LVC indicator.
_EXTRA_TEMPLATES = {
    "UC1.5": {
        "title": "Each entity keeps one LVC indicator",
        "applies_to": [1],
        "kind": "uniqueness",
        "params": {"key": ["entity_site", "entity_app", "entity_number"], "distinct": "status_lvc"},
    }
}


# The IP6.2 hello world overflows Hop Limit and Flow Label, so its script uses the Hop Limit seed rule.
_PREFERRED_SEEDS = {"IP6.2": "SEED6-HOP-LIMIT"}


def rule_template(requirement_id: str) -> dict | None:
    """Returns a draft rule for `requirement_id`, built from a seed rule, or None when there's none.

    An IPv6 draft carries `protocol: "ipv6"`, like a `SEED6-` rule.
    """
    if requirement_id in _EXTRA_TEMPLATES:
        template = _EXTRA_TEMPLATES[requirement_id]
    else:
        preferred = _PREFERRED_SEEDS.get(requirement_id)
        seeds = [r for r in load_seed_rules() if requirement_id in r.cites]
        seed = next((r for r in seeds if r.id == preferred), seeds[0] if seeds else None)
        if seed is None:
            return None
        template = {
            "title": seed.title,
            "applies_to": seed.applies_to,
            "kind": seed.kind,
            "protocol": seed.protocol,
            "params": seed.params.model_dump(),
        }
    slug = re.sub(r"[^a-z0-9]+", "", requirement_id.lower())
    return {"id": f"scripted-{slug}", "cites": [requirement_id], **template}


def _call(name: str, arguments: dict) -> ChatTurn:
    return ChatTurn(
        text=f"Scripted step: {name}.",
        tool_calls=[ToolCall(id=f"scripted-{name}", name=name, arguments=arguments)],
    )


def _first_sentence(text: str) -> str:
    return re.split(r"(?<=[.;:])\s", " ".join(text.split()), maxsplit=1)[0]


def _citations(search: dict) -> list[dict]:
    """Cites the first sentence of the first passage that `search_spec` returned, or nothing when it found none."""
    passages = search.get("passages") or []
    if not passages:
        return []
    return [{"chunk_id": passages[0]["chunk_id"], "quote": _first_sentence(passages[0]["text"])}]


def _observe(messages: list[dict]) -> ChatTurn:
    """Agrees with the verdict, citing the first sentence of the first `[chunk_id] text` passage in the prompt."""
    found = _PASSAGE.search(messages[0]["content"]) if messages else None
    citations = [{"chunk_id": found.group(1), "quote": _first_sentence(found.group(2))}] if found else []
    explanation = "The record matches the rule's verdict."
    return _call("observe", {"assessment": "agree", "explanation": explanation, "citations": citations, "fields": []})


_ROLE_TURNS = {
    "observe": _observe,
    "critique": lambda _messages: _call(
        "critique", {"stance": "uphold", "reason": "The cited passage supports the observation.", "citations": []}
    ),
    "decide": lambda _messages: _call("decide", {"action": "accept", "reason": "The observer found no disputes."}),
}


def _expect(messages: list[dict]) -> ChatTurn:
    """Answers BAU's expectation turn with `EXPECTATION`, citing the first evidence ID in the prompt, if any."""
    found = _PASSAGE.search(messages[0]["content"]) if messages else None
    return ChatTurn(text=f"{EXPECTATION} See [{found.group(1)}]." if found else EXPECTATION)


def _last_result(messages: list[dict], name: str) -> dict:
    for message in reversed(messages):
        if message.get("role") == "tool" and message.get("name") == name:
            return json.loads(message["content"])
    return {}


class ScriptedChat:
    """Replays search, propose, trial, and finish for the target requirement, then answers the role tools.

    Each controller loop turn waits `delay_s` seconds first, to pace the timeline. Role tool turns answer at once.
    """

    name = "scripted:demo"

    def __init__(self, delay_s: float | None = None):
        if delay_s is None:
            delay_s = float(os.environ.get(DELAY_ENV) or 0)
        self.delay_s = delay_s

    def chat(self, system: str, messages: list[dict], tools: list[ToolSpec], think: bool) -> ChatTurn:
        if not tools:
            return _expect(messages)
        role = next((t.name for t in tools if t.name in _ROLE_TURNS), None)
        if role is not None:
            return _ROLE_TURNS[role](messages)
        if self.delay_s:
            time.sleep(self.delay_s)
        match = _TARGET.search(system)
        if match is None:
            raise ProviderError(raw=system[:200], message="the scripted demo can't find the target requirement")
        requirement_id = match.group(1)
        turns = sum(1 for m in messages if m.get("role") == "assistant")
        draft = rule_template(requirement_id)
        if draft is None:
            return _call("finish", {"findings": [], "summary": f"The scripted demo has no rule for {requirement_id}."})
        if turns == 0:
            return _call("search_spec", {"query": draft["title"]})
        if turns == 1:
            citations = _citations(_last_result(messages, "search_spec"))
            return _call("propose_rule", {"rule": draft, "citations": citations})
        proposed = _last_result(messages, "propose_rule")
        rule_id = proposed.get("rule_id")
        if rule_id is None:
            return _call("finish", {"findings": [], "summary": "The scripted rule wasn't saved."})
        if turns == 2:
            return _call("trial_run", {"rule_id": rule_id})
        trial = _last_result(messages, "trial_run")
        if trial.get("outcome") == "fail":
            failed = trial.get("failed", 0)
            explanation = f"{draft['title']}: fails on {failed} {'packet' if failed == 1 else 'packets'}."
            return _call(
                "finish",
                {
                    "findings": [{"rule_id": rule_id, "explanation": explanation}],
                    "summary": f"{rule_id} found a fault.",
                },
            )
        return _call("finish", {"findings": [], "summary": f"{rule_id} passed, so there's nothing to report."})
