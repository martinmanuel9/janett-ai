from janett_ai.core.agent import preplan
from janett_ai.core.agent.preplan import BRIEF_HEADING, EVIDENCE_CHARS, EXPECTATION_CHARS, NO_EXPECTATION, pre_plan
from janett_ai.core.chunks import Chunk
from janett_ai.core.embeddings import EmbeddingError, embed_pending
from janett_ai.core.provider import ChatTurn, FakeChatProvider, ProviderError
from janett_ai.core.standard import StandardRequirement
from janett_ai.core.store import EMBED_DIM
from tests.agent_turns import EXPECTATION, expect, index_invented_spec


class FakeEmbedder:
    name = "fake"
    dimension = EMBED_DIM

    def embed(self, texts):
        return [[1.0] + [0.0] * (EMBED_DIM - 1) for _ in texts]


class DownEmbedder(FakeEmbedder):
    """Has the same name as `FakeEmbedder`, so search finds its vectors, but it can't embed the query."""

    def __init__(self, exc):
        self.exc = exc

    def embed(self, texts):
        raise self.exc


def run(ctx, turns, halted=lambda: None):
    model = FakeChatProvider(turns)
    steps = []
    brief = pre_plan(model, ctx, lambda kind, content: steps.append((kind, content)), halted, False)
    return model, steps, brief


def transitions(steps):
    return [(k, c["component"]) for k, c in steps if k.startswith("component_")]


def test_preplan_order(ctx):
    index_invented_spec(ctx.store)
    model, steps, brief = run(ctx, [expect()])
    assert [k for k, _ in steps] == [
        "component_start",
        "tool",
        "component_end",
        "component_start",
        "evidence",
        "component_end",
        "component_start",
        "expectation",
        "component_end",
    ]
    assert [c for k, c in transitions(steps) if k == "component_start"] == ["monitoring", "rag", "bau"]
    assert steps[1][1]["name"] == "capture_summary" and "dis_packets" in steps[1][1]["result"]
    assert [i["id"] for i in steps[4][1]["items"]] == ["p1#1"]
    assert steps[7][1]["text"] == EXPECTATION
    assert brief.startswith(BRIEF_HEADING)
    assert '"dis_packets"' in brief and "p1#1" in brief and EXPECTATION in brief
    ((system, messages, tools, _),) = model.calls
    assert tools == [] and "BAU" in system
    assert "[p1#1] Invented spec text for tests:" in messages[0]["content"]


def test_preplan_includes_standard_requirements(ctx):
    rows = [
        StandardRequirement(
            requirement_id="REQ-9",
            revision=1,
            text="The invented system shall declare the length of each protocol unit.",
            level="shall",
            status="approved",
        )
    ]
    ctx.store.upsert_standard_requirements(rows)
    _, steps, brief = run(ctx, [expect()])
    (evidence,) = [c for k, c in steps if k == "evidence"]
    assert [(i["id"], i["source"]) for i in evidence["items"]] == [("REQ-9", "standard")]
    assert "REQ-9" in brief


def test_preplan_of_an_ipv6_run_has_no_standard_requirements(ctx6):
    ctx6.store.upsert_standard_requirements(
        [
            StandardRequirement(
                requirement_id="REQ-9",
                revision=1,
                text="The invented system shall declare the next header.",
                level="shall",
                status="approved",
            )
        ]
    )
    _, steps, brief = run(ctx6, [expect()])
    (evidence,) = [c for k, c in steps if k == "evidence"]
    assert all(i["source"] != "standard" for i in evidence["items"])
    assert "REQ-9" not in brief


def test_preplan_survives_embedder_down(ctx):
    index_invented_spec(ctx.store)
    embed_pending(ctx.store, FakeEmbedder(), "dis")
    # A query the embedder can't embed falls back to keyword search, so the evidence is still there.
    ctx.embedder = DownEmbedder(EmbeddingError("down"))
    _, steps, _ = run(ctx, [expect()])
    assert ("component_end", "rag") in transitions(steps)
    (evidence,) = [c for k, c in steps if k == "evidence"]
    assert [i["id"] for i in evidence["items"]] == ["p1#1"]
    # Any other failure costs the brief its evidence, and BAU still runs.
    ctx.embedder = DownEmbedder(RuntimeError("socket closed"))
    model, steps, brief = run(ctx, [expect()])
    (error,) = [c for k, c in steps if k == "component_error"]
    assert (error["component"], error["message"]) == ("rag", "RuntimeError: socket closed")
    assert [c for k, c in transitions(steps) if k == "component_end"] == ["monitoring", "bau"]
    assert len(model.calls) == 1
    assert "RAG Knowledge found no evidence" in model.calls[0][1][0]["content"]
    assert "evidence found" not in brief and EXPECTATION in brief


def test_preplan_stops_when_halted(ctx):
    steps_seen = []
    model = FakeChatProvider([expect()])

    def record(kind, content):
        steps_seen.append((kind, content))

    def halted():
        return "stopped by the user" if ("component_end", "monitoring") in transitions(steps_seen) else None

    brief = pre_plan(model, ctx, record, halted, False)
    assert transitions(steps_seen) == [("component_start", "monitoring"), ("component_end", "monitoring")]
    assert model.calls == []
    assert '"dis_packets"' in brief and "BAU, what to expect" not in brief


def test_preplan_halted_at_once_returns_none(ctx):
    model, steps, brief = run(ctx, [expect()], halted=lambda: "time limit reached")
    assert (steps, brief, model.calls) == ([], None, [])


def test_evidence_is_capped(ctx, monkeypatch):
    many = [Chunk("dis", f"p{i}#1", i, 1, 0, 500, f"Invented passage {i}. " + "word " * 100) for i in range(100)]
    monkeypatch.setattr(preplan, "search_passages", lambda *_args: many)
    model, steps, _ = run(ctx, [expect()])
    (evidence,) = [c for k, c in steps if k == "evidence"]
    assert sum(len(i["text"]) for i in evidence["items"]) <= EVIDENCE_CHARS
    assert EVIDENCE_CHARS == 8000
    assert 10 < len(evidence["items"]) < 100
    prompt = model.calls[0][1][0]["content"]
    assert "p99#1" not in prompt


def test_evidence_is_deduplicated(ctx, monkeypatch):
    same = Chunk("dis", "p1#1", 1, 1, 0, 10, "Invented passage.")
    twin = Chunk("dis", "p2#1", 2, 1, 0, 10, "Invented   passage.")
    monkeypatch.setattr(preplan, "search_passages", lambda *_args: [same, same, twin])
    _, steps, _ = run(ctx, [expect()])
    (evidence,) = [c for k, c in steps if k == "evidence"]
    assert [i["id"] for i in evidence["items"]] == ["p1#1"]


def test_expectation_is_capped(ctx):
    _, steps, _ = run(ctx, [ChatTurn(text="Expect this. " * 500)])
    (expectation,) = [c for k, c in steps if k == "expectation"]
    assert len(expectation["text"]) <= EXPECTATION_CHARS == 1600


def test_empty_expectation_is_an_error(ctx):
    _, steps, brief = run(ctx, [ChatTurn(text="  ")])
    (error,) = [c for k, c in steps if k == "component_error"]
    assert (error["component"], error["message"]) == ("bau", f"ValueError: {NO_EXPECTATION}")
    assert "BAU, what to expect" not in brief


def test_every_part_failing_returns_none(ctx, monkeypatch):
    monkeypatch.setattr(preplan, "call_tool", lambda *_args: {"error": "no capture"})

    def broken(*_args, **_kwargs):
        raise RuntimeError("search broke")

    monkeypatch.setattr(preplan, "search_passages", broken)
    _, steps, brief = run(ctx, [ProviderError(message="connection refused")])
    assert brief is None
    assert [c for k, c in transitions(steps) if k == "component_error"] == ["monitoring", "rag", "bau"]
    assert "connection refused" in [c for k, c in steps if k == "component_error"][2]["message"]
