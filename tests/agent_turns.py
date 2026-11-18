"""Canned agent turns that the loop and API tests share."""

from janett_ai.core.chunks import index_chunks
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
# Invented text that stands in for the licensed DIS standard. `happy_turns` cites it.
SPEC_PAGE = "Invented spec text for tests: the declared length of every protocol unit counts its octets exactly."
CITATIONS = [{"chunk_id": "p1#1", "quote": "the declared length of every protocol unit counts its octets exactly"}]


def index_invented_spec(store):
    """Indexes `SPEC_PAGE` as page 1 of the DIS corpus, so `happy_turns` findings are confirmed."""
    store.replace_spec_pages([(1, SPEC_PAGE)], "dis")
    index_chunks(store, "dis")


def call(name, arguments, id="c1"):
    return ChatTurn(tool_calls=[ToolCall(id=id, name=name, arguments=arguments)])


def finish(findings=(), summary="done"):
    return call("finish", {"findings": list(findings), "summary": summary})


def happy_turns():
    """Propose a UC1.4 length rule that cites `SPEC_PAGE`, trial-run it, and report its failure."""
    return [
        call("propose_rule", {"rule": DRAFT, "citations": CITATIONS}),
        call("trial_run", {"rule_id": "AI-uc14-len"}),
        finish([{"rule_id": "AI-uc14-len", "explanation": "bad length"}]),
    ]


# Invented expectation text. A run's first model call is BAU's expectation turn, which offers no tools.
EXPECTATION = "Compliant packets declare their true length; noncompliant ones don't. See [p1#1]."


def expect(text=EXPECTATION):
    """BAU's expectation turn, which every agent-loop round of a run starts with."""
    return ChatTurn(text=text)
