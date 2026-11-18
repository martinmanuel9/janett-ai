"""Split indexed specification pages into passages and search them by keyword."""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from janett_ai.core.store import Store

_BLANK_LINES = re.compile(r"\n[ \t]*\n\s*")
_SENTENCE_END = re.compile(r"(?<=[.;:])\s+")
_DIGITS = re.compile(r"[0-9]+")


def is_number(text: str) -> bool:
    """Says whether `text` is ASCII digits only. `str.isdigit` also accepts digits like `²` that `int` rejects."""
    return _DIGITS.fullmatch(text) is not None


@dataclass(frozen=True)
class Chunk:
    """One passage of a page. `start` and `end` are offsets into the page text, and `passage` counts from 1."""

    corpus: str
    chunk_id: str
    page: int | str
    passage: int
    start: int
    end: int
    text: str


def chunk_id_for(page: int | str, passage: int) -> str:
    """Returns the passage ID: `"8200 §3#2"` for an RFC section, or `"p42#3"` for a DIS page."""
    return f"{page}#{passage}" if isinstance(page, str) else f"p{page}#{passage}"


def parse_chunk_id(chunk_id: str) -> tuple[int | str, int] | None:
    """Returns the (page, passage) that `chunk_id_for` built `chunk_id` from, or None when it isn't a passage ID."""
    page, sep, passage = chunk_id.rpartition("#")
    if not sep or not is_number(passage) or not page:
        return None
    if page.startswith("p") and is_number(page[1:]):
        return int(page[1:]), int(passage)
    if " §" in page:
        return page, int(passage)
    return None


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _split_block(text: str, start: int, end: int, max_chars: int) -> list[tuple[int, int]]:
    """Splits one block that exceeds `max_chars` at sentence ends, then hard-splits any sentence still too long."""
    sentences = []
    cursor = start
    for gap in _SENTENCE_END.finditer(text, start, end):
        sentences.append((cursor, gap.start()))
        cursor = gap.end()
    sentences.append((cursor, end))
    pieces: list[tuple[int, int]] = []
    for s, e in sentences:
        while e - s > max_chars:
            pieces.append((s, s + max_chars))
            s += max_chars
        pieces.append((s, e))
    spans: list[tuple[int, int]] = []
    current: tuple[int, int] | None = None
    for s, e in pieces:
        if current and e - current[0] > max_chars:
            spans.append(current)
            current = None
        current = (current[0], e) if current else (s, e)
    if current:
        spans.append(current)
    return spans


def chunk_spans(text: str, max_chars: int = 800, min_chars: int = 80) -> list[tuple[int, int]]:
    """Returns (start, end) offsets of the passages of `text`.

    Blank lines separate blocks. A block over `max_chars` splits at sentence ends. A block under `min_chars`
    merges into the next one unless the result would exceed `max_chars`.
    """
    blocks = []
    cursor = 0
    for gap in [*_BLANK_LINES.finditer(text), None]:
        s, e = _trim(text, cursor, gap.start() if gap else len(text))
        if s < e:
            blocks.append((s, e))
        if gap:
            cursor = gap.end()
    pieces = []
    for s, e in blocks:
        pieces.extend(_split_block(text, s, e, max_chars) if e - s > max_chars else [(s, e)])
    spans: list[tuple[int, int]] = []
    pending: tuple[int, int] | None = None
    for s, e in pieces:
        if pending:
            if e - pending[0] <= max_chars:
                s = pending[0]
            else:
                spans.append(pending)
        pending = (s, e) if e - s < min_chars else None
        if pending is None:
            spans.append((s, e))
    if pending:
        spans.append(pending)
    return spans


def index_chunks(store: "Store", corpus: str) -> int:
    """Chunks every page of `corpus`, replaces its stored chunks, and returns the chunk count."""
    chunks = []
    for page in store.spec_pages(corpus):
        text = store.spec_page(corpus, page)
        for passage, (start, end) in enumerate(chunk_spans(text or ""), start=1):
            chunks.append(Chunk(corpus, chunk_id_for(page, passage), page, passage, start, end, text[start:end]))
    store.replace_chunks(corpus, chunks)
    return len(chunks)


def keyword_chunks(store: "Store", query: str, corpus: str, k: int) -> list[Chunk]:
    """Returns up to `k` passages of `corpus` that match `query`, best match first.

    Passages that contain the query verbatim, such as an exact section number or requirement ID, come first.
    Then come passages that match any word of the query.
    """
    words = re.findall(r"[A-Za-z0-9]+", query)
    if not words:
        return []
    exact = store.chunks_containing(query.strip(), k, corpus)
    seen = {c.chunk_id for c in exact}
    fuzzy = store.search_chunks_fts(" OR ".join(f'"{w}"' for w in words), k, corpus)
    return [*exact, *(c for c in fuzzy if c.chunk_id not in seen)][:k]
