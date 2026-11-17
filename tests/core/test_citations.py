import pytest
from pydantic import ValidationError

from janett_ai.core.chunks import index_chunks
from janett_ai.core.citations import Citation, cite_chunk, normalize, resolve
from janett_ai.core.spec import index_rfcs
from janett_ai.core.store import Store

_PAGE = "Invented first passage about quartz fields, long enough to stand alone as one block of text here.\n\nSecond invented passage mentions amber lattices, also long enough to be its own passage in this page."


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    yield s
    s.close()


def test_resolve_quote_ignoring_whitespace(store):
    index_rfcs(store)
    quote = "Decremented by 1 by each node that forwards the packet."
    result = resolve(store, Citation(corpus="ipv6", page="8200 §3", quote=quote))
    assert result.status == "verified"
    assert result.label == "RFC 8200 §3"
    page = store.spec_page("ipv6", "8200 §3")
    assert normalize(page[result.start : result.end]) == normalize(quote)
    assert result.chunk_id is not None
    missing = resolve(store, Citation(corpus="ipv6", page="8200 §3", quote="This sentence is not in the section."))
    assert missing.status == "invalid"
    assert missing.reason == "Quote not found in RFC 8200 §3"


def test_resolve_location_reads_passage_text(store):
    store.replace_spec_pages([(1, _PAGE)], "dis")
    index_chunks(store, "dis")
    result = resolve(store, Citation(corpus="dis", page=1, passage=1))
    assert result.status == "verified"
    assert result.quote == store.chunk("dis", "p1#1").text
    assert result.label == "DIS p. 1"
    assert resolve(store, Citation(corpus="dis", page=1, passage=9)).status == "invalid"


def test_resolve_unindexed_dis_is_unverified(store):
    result = resolve(store, Citation(corpus="dis", page=1, quote="anything"))
    assert result.status == "unverified"
    assert result.reason == "Quote needs the DIS spec"


def test_resolve_unindexed_ipv6_is_unverified(store):
    result = resolve(store, Citation(corpus="ipv6", page="8200 §3", quote="anything"))
    assert result.reason == "Quote needs the IPv6 RFCs"


def test_cite_chunk_rejects_quote_from_another_chunk(store):
    store.replace_spec_pages([(1, _PAGE)], "dis")
    index_chunks(store, "dis")
    assert cite_chunk(store, "dis", "p1#1", "quartz fields").status == "verified"
    other = cite_chunk(store, "dis", "p1#1", "amber lattices")
    assert other.status == "invalid"
    ok = cite_chunk(store, "dis", "p1#2", "amber   lattices")
    assert ok.status == "verified"
    assert _PAGE[ok.start : ok.end] == "amber lattices"


def test_citation_needs_quote_or_passage():
    with pytest.raises(ValidationError):
        Citation(corpus="dis", page=1)
