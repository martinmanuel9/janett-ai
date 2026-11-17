import os
from pathlib import Path

import pytest

from janett_ai.core.agent.tools import call_tool
from janett_ai.core.chunks import index_chunks, parse_chunk_id
from janett_ai.core.citations import Citation, cite_chunk, rule_citations
from janett_ai.core.rules.model import load_seed_rules, rule_json_schema
from janett_ai.core.spec import index_pdf, index_rfcs
from janett_ai.core.store import Store

SPEC_PDF = Path(os.environ.get("JANETT_TEST_SPEC_PDF", "~/repos/janett-ai/standards/12781_2012.pdf")).expanduser()
_PAGE = "Invented first passage about quartz fields, long enough to stand alone as one block of text here.\n\nSecond invented passage mentions amber lattices, also long enough to be its own passage in this page."


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    yield s
    s.close()


def _seeds(protocol):
    return [r for r in load_seed_rules() if r.protocol == protocol]


def _ipv6_rule(**over):
    rule = {
        "id": "AI-hop",
        "title": "Hop limit is 0 to 255",
        "cites": ["IP6.2"],
        "applies_to": None,
        "kind": "field",
        "params": {"field": "hop_limit", "op": "range", "value": [0, 255]},
    }
    return {**rule, **over}


def _uc14_rule():
    seed = next(r for r in load_seed_rules() if r.id == "SEED-LENGTH")
    return {
        "id": "AI-len",
        "title": "Length matches",
        "cites": ["UC1.4"],
        "applies_to": seed.applies_to,
        "kind": seed.kind,
        "params": seed.params.model_dump(),
    }


def test_every_seed_rule_has_a_citation():
    assert all(rule.citations for rule in load_seed_rules())


def test_ipv6_seed_citations_verify(store):
    index_rfcs(store)
    for rule in _seeds("ipv6"):
        statuses = [(c.status, c.reason) for c in rule_citations(store, rule)]
        assert statuses and all(s == ("verified", "Quote found") for s in statuses), (rule.id, statuses)


@pytest.mark.skipif(not SPEC_PDF.exists(), reason="the licensed DIS PDF isn't available")
def test_dis_seed_citations_verify_with_the_pdf(store):
    index_pdf(store, SPEC_PDF)
    for rule in _seeds("dis"):
        statuses = [c.status for c in rule_citations(store, rule)]
        assert statuses and set(statuses) == {"verified"}, (rule.id, statuses)


def test_dis_seed_citations_carry_no_text():
    for rule in _seeds("dis"):
        assert all(c.corpus == "dis" and c.quote is None and c.passage for c in rule.citations), rule.id


def test_rule_schema_leaves_out_citations():
    schema = rule_json_schema()
    assert "citations" not in schema["properties"]
    assert "Citation" not in schema.get("$defs", {})


def test_parse_chunk_id():
    assert parse_chunk_id("p42#3") == (42, 3)
    assert parse_chunk_id("8200 §3#2") == ("8200 §3", 2)
    assert parse_chunk_id("4291 §2.7#1") == ("4291 §2.7", 1)
    assert parse_chunk_id("nonsense") is None
    assert parse_chunk_id("p4x#1") is None


def test_cite_chunk_on_an_unindexed_corpus_is_unverified(store):
    dis = cite_chunk(store, "dis", "p12#1", "anything")
    assert (dis.status, dis.reason, dis.page) == ("unverified", "Quote needs the DIS spec", 12)
    ipv6 = cite_chunk(store, "ipv6", "8200 §3#2", "anything")
    assert (ipv6.status, ipv6.reason, ipv6.page) == ("unverified", "Quote needs the IPv6 RFCs", "8200 §3")
    assert cite_chunk(store, "dis", "garbage", "anything").status == "invalid"


def test_cite_chunk_reads_the_page_from_the_stored_passage(store):
    store.replace_spec_pages([(7, _PAGE)], "dis")
    index_chunks(store, "dis")
    missing = cite_chunk(store, "dis", "p7#9", "quartz")
    assert (missing.status, missing.page) == ("invalid", 7)
    bad = cite_chunk(store, "dis", "garbage", "quartz")
    assert bad.status == "invalid" and "garbage" in bad.reason


def test_propose_rule_rejects_an_invalid_quote_when_the_rfcs_are_indexed(ctx6):
    index_rfcs(ctx6.store)
    chunk = next(c for c in ctx6.store.chunks_on_page("ipv6", "8200 §3") if "Hop Limit" in c.text)
    citations = [{"chunk_id": chunk.chunk_id, "quote": "This sentence is not in the RFC."}]
    out = call_tool(ctx6, "propose_rule", {"rule": _ipv6_rule(), "citations": citations})
    assert out == {"error": f"No citation checks out. {chunk.chunk_id}: Quote not found in RFC 8200 §3"}
    assert ctx6.proposed == {}
    out = call_tool(ctx6, "propose_rule", {"rule": _ipv6_rule()})
    assert "error" in out and "cite" in out["error"]


def test_propose_rule_stores_verified_citations(ctx6):
    index_rfcs(ctx6.store)
    chunk = next(c for c in ctx6.store.chunks_on_page("ipv6", "8200 §3") if "Decremented by 1" in c.text)
    quote = "Decremented by 1 by each node that forwards the packet."
    citations = [
        {"chunk_id": chunk.chunk_id, "quote": quote},
        {"chunk_id": chunk.chunk_id, "quote": "Not in the RFC."},
    ]
    out = call_tool(ctx6, "propose_rule", {"rule": _ipv6_rule(citations=[{"corpus": "dis", "page": 1, "passage": 1}])})
    assert "error" in out  # citations inside the rule don't count; they go in the citations argument
    out = call_tool(ctx6, "propose_rule", {"rule": _ipv6_rule(), "citations": citations})
    assert "rule_id" in out, out
    (stored,) = [r for r in ctx6.store.rules() if r.id == out["rule_id"]]
    assert stored.citations == [Citation(corpus="ipv6", page="8200 §3", quote=quote)]
    trial = call_tool(ctx6, "trial_run", {"rule_id": out["rule_id"]})
    assert trial["outcome"] == "fail"
    call_tool(ctx6, "finish", {"findings": [{"rule_id": out["rule_id"], "explanation": "x"}], "summary": ""})
    (finding,) = ctx6.findings
    assert (finding.status, finding.reason) == ("confirmed", "")


@pytest.mark.parametrize("citations", [None, [{"chunk_id": "p59#2", "quote": "an invented quote"}]])
def test_propose_rule_accepts_uncited_dis_rule_without_pdf_and_finding_is_inconclusive(ctx, citations):
    args = {"rule": _uc14_rule()} | ({"citations": citations} if citations else {})
    out = call_tool(ctx, "propose_rule", args)
    assert "rule_id" in out, out
    stored = ctx.proposed[out["rule_id"]]
    assert stored.citations == ([Citation(corpus="dis", page=59, quote="an invented quote")] if citations else [])
    assert call_tool(ctx, "trial_run", {"rule_id": out["rule_id"]})["outcome"] == "fail"
    call_tool(ctx, "finish", {"findings": [{"rule_id": out["rule_id"], "explanation": "x"}], "summary": ""})
    (finding,) = ctx.findings
    assert (finding.status, finding.reason) == ("inconclusive", "Quote needs the DIS spec")


def test_uncited_finding_with_the_spec_indexed_cites_no_source(ctx):
    rule_id = call_tool(ctx, "propose_rule", {"rule": _uc14_rule()})["rule_id"]
    call_tool(ctx, "trial_run", {"rule_id": rule_id})
    ctx.store.replace_spec_pages([(1, _PAGE)], "dis")
    index_chunks(ctx.store, "dis")
    call_tool(ctx, "finish", {"findings": [{"rule_id": rule_id, "explanation": "x"}], "summary": ""})
    (finding,) = ctx.findings
    assert (finding.status, finding.reason) == ("inconclusive", "The rule cites no source.")


@pytest.mark.parametrize("citations", ["x", [{"chunk_id": 1, "quote": "q"}], [{"chunk_id": "p1#1"}]])
def test_propose_rule_rejects_malformed_citations(ctx, citations):
    out = call_tool(ctx, "propose_rule", {"rule": _uc14_rule(), "citations": citations})
    assert "citations" in out["error"]
