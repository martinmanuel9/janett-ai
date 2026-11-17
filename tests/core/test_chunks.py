from itertools import pairwise

from janett_ai.core.chunks import chunk_id_for, chunk_spans, index_chunks, keyword_chunks, parse_chunk_id
from janett_ai.core.spec import index_rfcs
from janett_ai.core.store import Store


def test_chunk_spans_split_blank_lines_and_merge_short_blocks():
    paragraph = "This paragraph is long enough to stand on its own as a passage of the invented text. " * 2
    heading = "A short heading"
    merged = f"{heading}\n\n{paragraph.strip()}"
    assert chunk_spans(merged) == [(0, len(merged))]
    two = f"{paragraph.strip()}\n\n{paragraph.strip()}"
    spans = chunk_spans(two)
    assert len(spans) == 2
    assert all(two[s:e] == paragraph.strip() for s, e in spans)


def test_chunk_spans_split_long_text_without_blank_lines_at_sentence_ends():
    text = "\n".join(f"Sentence number {i} says something invented about the field." for i in range(60))
    assert len(text) > 3000
    spans = chunk_spans(text)
    assert len(spans) > 1
    for s, e in spans:
        assert e - s <= 800
        assert text[e - 1] == "."
    assert all(a_end <= b_start for (_, a_end), (b_start, _) in pairwise(spans))
    assert spans[0][0] == 0
    assert spans[-1][1] == len(text)
    covered = "".join(text[s:e] for s, e in spans).replace("\n", "").replace(" ", "")
    assert covered == text.replace("\n", "").replace(" ", "")


def test_chunk_spans_hard_split_unbroken_text():
    text = "x" * 2000
    spans = chunk_spans(text)
    assert spans == [(0, 800), (800, 1600), (1600, 2000)]


def test_chunk_ids():
    assert chunk_id_for("8200 §3", 2) == "8200 §3#2"
    assert chunk_id_for(42, 3) == "p42#3"


def test_parse_chunk_id_accepts_ascii_digits_only():
    assert parse_chunk_id("p42#3") == (42, 3)
    assert parse_chunk_id("8200 §3#2") == ("8200 §3", 2)
    assert parse_chunk_id("p1#²") is None
    assert parse_chunk_id("p²#1") is None
    assert parse_chunk_id("8200 §3#٣") is None


def test_index_rfcs_creates_chunks(tmp_path):
    store = Store(tmp_path / "t.db")
    index_rfcs(store)
    assert store.chunk_count("ipv6") > 100
    for page in store.spec_pages("ipv6")[:40]:
        text = store.spec_page("ipv6", page)
        for chunk in store.chunks_on_page("ipv6", page):
            assert chunk.text == text[chunk.start : chunk.end]
    store.close()


def test_keyword_chunks(tmp_path):
    store = Store(tmp_path / "t.db")
    store.replace_spec_pages(
        [(1, "Invented zebra stripes appear on the field."), (2, "Nothing relevant here at all.")], "dis"
    )
    assert index_chunks(store, "dis") == 2
    hits = keyword_chunks(store, "zebra", "dis", 5)
    assert [h.chunk_id for h in hits] == ["p1#1"]
    assert keyword_chunks(store, "?!", "dis", 5) == []
    assert keyword_chunks(store, "zebra", "ipv6", 5) == []
    store.close()
