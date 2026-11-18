from janett_ai.core.agent import preplan
from janett_ai.core.agent.preplan import (
    BRIEF_CHARS,
    BRIEF_HEADING,
    CHECKLIST_HEADING,
    CLAUSE_CHARS,
    EVIDENCE_CHARS,
    EXPECTATION_CHARS,
    MAX_CLAUSES,
    NO_EXPECTATION,
    PASSAGE_CHARS,
    SUMMARY_CHARS,
    pre_plan,
    split_clauses,
)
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
    assert "Invented spec text for tests:" in brief and "DIS p. 1" in brief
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
    assert "REQ-9" in brief and "(shall)" in brief and "declare the length of each protocol unit" in brief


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
    assert '"dis_packets"' in brief and EXPECTATION in brief
    assert "cite those chunk_id" not in brief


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


def many_passages(count=20, words=100):
    return [Chunk("dis", f"p{i}#1", i, 1, 0, 500, f"Invented passage {i}. " + "word " * words) for i in range(count)]


def test_brief_limits_are_stated():
    assert (SUMMARY_CHARS, PASSAGE_CHARS, preplan.BRIEF_PASSAGES) == (1500, 4000, 5)
    assert BRIEF_CHARS >= SUMMARY_CHARS + PASSAGE_CHARS + EXPECTATION_CHARS


def test_brief_has_the_capture_summary_within_the_cap(ctx, monkeypatch):
    big = {"dis_packets": 3, "pad": ["x" * 50 for _ in range(100)]}
    monkeypatch.setattr(preplan, "call_tool", lambda *_args: big)
    _, _, brief = run(ctx, [expect()])
    (line,) = [ln for ln in brief.splitlines() if ln.startswith("- Monitoring")]
    prefix = "- Monitoring, capture summary: "
    assert '"dis_packets":3' in line
    assert 0 < len(line) - len(prefix) <= SUMMARY_CHARS


def test_brief_has_each_passage_id_label_and_text(ctx, monkeypatch):
    chunks = [
        Chunk("dis", "p7#1", 7, 1, 0, 40, "Invented seven text."),
        Chunk("dis", "p9#2", 9, 2, 0, 40, "Invented nine   text."),
    ]
    monkeypatch.setattr(preplan, "search_passages", lambda *_args: chunks)
    _, _, brief = run(ctx, [expect()])
    assert "[p7#1] (DIS p. 7) Invented seven text." in brief
    assert "[p9#2] (DIS p. 9) Invented nine text." in brief


def test_brief_has_at_most_five_passages_and_four_thousand_characters(ctx, monkeypatch):
    monkeypatch.setattr(preplan, "search_passages", lambda *_args: many_passages())
    _, _, brief = run(ctx, [expect()])
    assert all(f"[p{i}#1]" in brief for i in range(5))
    assert "[p5#1]" not in brief
    shown = [ln for ln in brief.splitlines() if ln.startswith("  [p")]
    assert len(shown) == 5
    # Five passages of about 600 characters fit; shrink the cap pressure with larger ones.
    monkeypatch.setattr(preplan, "search_passages", lambda *_args: many_passages(count=5, words=400))
    _, _, brief = run(ctx, [expect()])
    shown = [ln for ln in brief.splitlines() if ln.startswith("  [p")]
    texts = [ln.split(") ", 1)[1] for ln in shown]
    assert 1 < len(shown) < 5
    assert sum(len(t) for t in texts) <= PASSAGE_CHARS
    assert texts[-1].endswith("…")


def test_brief_tells_planning_the_evidence_is_gathered(ctx):
    index_invented_spec(ctx.store)
    _, _, brief = run(ctx, [expect()])
    assert "already gathered" in brief
    assert "cite those chunk_id" in brief and "search_spec only" in brief


def test_brief_without_passages_does_not_claim_them(ctx, monkeypatch):
    monkeypatch.setattr(preplan, "search_passages", lambda *_args: [])
    _, _, brief = run(ctx, [ChatTurn(text="Expect plain.")])
    assert "cite those chunk_id" not in brief and "these passages" not in brief
    assert "search_spec" in brief


def test_brief_of_an_ipv6_run_has_no_standard_requirements_section(ctx6):
    _, _, brief = run(ctx6, [expect()])
    assert "standard requirements" not in brief.lower()


def test_brief_survives_a_rag_failure(ctx, monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("search broke")

    monkeypatch.setattr(preplan, "search_passages", broken)
    _, _, brief = run(ctx, [ChatTurn(text="Expect plain.")])
    assert '"dis_packets"' in brief and "Expect plain." in brief
    assert "[p1#1]" not in brief


def test_brief_stays_within_its_total(ctx, monkeypatch):
    rows = [
        StandardRequirement(
            requirement_id=f"REQ-{i}",
            revision=1,
            text="The invented system shall do things. " * 60,
            level="shall",
            status="approved",
        )
        for i in range(8)
    ]
    ctx.store.upsert_standard_requirements(rows)
    monkeypatch.setattr(preplan, "search_passages", lambda *_args: many_passages(count=5, words=400))
    monkeypatch.setattr(preplan, "call_tool", lambda *_args: {"pad": "x" * 5000})
    _, _, brief = run(ctx, [ChatTurn(text="Expect this. " * 500)])
    assert len(brief) <= BRIEF_CHARS


CHECKLIST = (
    "Clauses:\n"
    "C1: The length field counts every octet.\n"
    "- **C2:** The version matches the standard in use, such as 7.\n"
    "C3: \n"
    "C1: The length field counts every octet.\n"
    "Compliant packets declare their true length."
)


def test_split_clauses_takes_the_labeled_lines():
    clauses, rest = split_clauses(CHECKLIST)
    assert clauses == ["The length field counts every octet.", "The version matches the standard in use, such as 7."]
    assert rest == "Compliant packets declare their true length."


def test_split_clauses_without_a_checklist_keeps_the_text():
    assert split_clauses(EXPECTATION) == ([], EXPECTATION)


def test_split_clauses_caps_count_and_length():
    text = "\n".join(f"C{i}: {'x' * 300} {i}" for i in range(1, 10))
    clauses, _ = split_clauses(text)
    assert len(clauses) == MAX_CLAUSES == 6
    assert all(len(c) <= CLAUSE_CHARS == 160 for c in clauses)


def test_bau_asks_for_clauses_and_the_requirement_text_wins(ctx):
    model, _, _ = run(ctx, [expect()])
    ((_, messages, _, _),) = model.calls
    prompt = messages[0]["content"]
    assert "Clauses:" in prompt and "C1: <condition>" in prompt
    assert "The requirement's own text wins over the standard's wording." in prompt


def test_preplan_sets_the_checklist_and_lists_it_in_the_brief(ctx):
    _, steps, brief = run(ctx, [expect(CHECKLIST)])
    (expectation,) = [c for k, c in steps if k == "expectation"]
    assert expectation["clauses"] == ctx.clauses and len(ctx.clauses) == 2
    assert expectation["text"] == "Compliant packets declare their true length."
    assert CHECKLIST_HEADING in brief
    assert "  C2: The version matches the standard in use, such as 7." in brief
    assert brief.index(CHECKLIST_HEADING) < brief.index("- BAU, what to expect:")


def test_preplan_without_clauses_clears_an_earlier_checklist(ctx):
    ctx.clauses = ["left over from an earlier round"]
    _, _, brief = run(ctx, [expect()])
    assert ctx.clauses is None and CHECKLIST_HEADING not in brief


def test_a_failed_bau_leaves_no_checklist(ctx):
    ctx.clauses = ["left over from an earlier round"]
    run(ctx, [ChatTurn(text="")])
    assert ctx.clauses is None


def test_brief_with_a_full_checklist_stays_within_its_total(ctx, monkeypatch):
    long = "\n".join(f"C{i}: {'y' * 200} {i}" for i in range(1, 10)) + "\n" + "z" * 5000
    _, _, brief = run(ctx, [expect(long)])
    assert len(brief) <= BRIEF_CHARS
