"""Canned agent turns that the loop and API tests share."""

from janett_ai.core.provider import ChatTurn, ToolCall
from janett_ai.core.rules.model import load_seed_rules

SEED = next(r for r in load_seed_rules() if r.id == "SEED-LENGTH")
DRAFT = {
    "id": "uc14-len",
    "title": "Length matches",
    "cites": ["UC1.4"],
    "applies_to": SEED.applies_to,
    "kind": SEED.kind,
    "params": SEED.params.model_dump(),
}


def call(name, arguments, id="c1"):
    return ChatTurn(tool_calls=[ToolCall(id=id, name=name, arguments=arguments)])


def finish(findings=(), summary="done"):
    return call("finish", {"findings": list(findings), "summary": summary})


def happy_turns():
    """Propose a UC1.4 length rule, trial-run it, and report its failure."""
    return [
        call("propose_rule", {"rule": DRAFT}),
        call("trial_run", {"rule_id": "AI-uc14-len"}),
        finish([{"rule_id": "AI-uc14-len", "explanation": "bad length"}]),
    ]
