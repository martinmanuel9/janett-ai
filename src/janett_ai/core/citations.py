"""Check that a cited quote or passage exists in the indexed specification text."""

import re
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, model_validator

from janett_ai.core.chunks import Chunk, chunk_id_for, is_number, parse_chunk_id

if TYPE_CHECKING:  # the store imports rules, and rules import Citation
    from janett_ai.core.rules.model import Rule
    from janett_ai.core.store import Store

UNINDEXED = {"dis": "Quote needs the DIS spec", "ipv6": "Quote needs the IPv6 RFCs"}


class Citation(BaseModel):
    """A location in a specification with a quote, a passage number, or both."""

    corpus: Literal["dis", "ipv6"]
    page: int | str
    quote: str | None = None
    passage: int | None = None

    @model_validator(mode="after")
    def _needs_quote_or_passage(self) -> "Citation":
        if not self.quote and self.passage is None:
            raise ValueError("A citation needs a quote or a passage.")
        return self


class ResolvedCitation(BaseModel):
    """The result of checking a citation. `start` and `end` are offsets into the page text."""

    corpus: str
    page: int | str
    chunk_id: str | None = None
    quote: str | None = None
    start: int | None = None
    end: int | None = None
    status: Literal["verified", "unverified", "invalid"]
    reason: str
    label: str


def normalize(text: str) -> str:
    """Collapses whitespace runs to one space and strips the ends."""
    return " ".join(text.split())


def page_label(corpus: str, page: int | str) -> str:
    """Returns the label of a spec page: `"RFC 8200 §3"` or `"DIS p. 12"`."""
    return f"RFC {page}" if corpus == "ipv6" else f"DIS p. {page}"


def _locate(text: str, quote: str) -> tuple[int, int] | None:
    """Finds `quote` in `text` ignoring whitespace differences. Returns offsets into `text`."""
    wanted = normalize(quote)
    if not wanted:
        return None
    squeezed = []
    origin = []
    for match in re.finditer(r"\S+", text):
        if squeezed:
            squeezed.append(" ")
            origin.append(match.start())
        squeezed.extend(match.group())
        origin.extend(range(match.start(), match.end()))
    at = "".join(squeezed).find(wanted)
    if at < 0:
        return None
    return origin[at], origin[at + len(wanted) - 1] + 1


def _result(corpus: str, page: int | str, status: str, reason: str, **fields) -> ResolvedCitation:
    return ResolvedCitation(
        corpus=corpus, page=page, status=status, reason=reason, label=page_label(corpus, page), **fields
    )


def _verified(chunk: Chunk, quote: str, start: int, end: int) -> ResolvedCitation:
    return _result(
        chunk.corpus, chunk.page, "verified", "Quote found", chunk_id=chunk.chunk_id, quote=quote, start=start, end=end
    )


def cite_chunk(store: "Store", corpus: str, chunk_id: str, quote: str) -> ResolvedCitation:
    """Checks that `quote` appears inside the passage `chunk_id`.

    A `chunk_id` that isn't a passage ID gives `invalid`. Otherwise a corpus with no passages gives `unverified`,
    as `resolve` does, and a missing passage or quote gives `invalid`.
    """
    parsed = parse_chunk_id(chunk_id)
    if parsed is None:
        return _result(corpus, chunk_id, "invalid", f"{chunk_id!r} isn't a passage ID", chunk_id=chunk_id)
    page = parsed[0]
    if store.chunk_count(corpus) == 0:
        return _result(corpus, page, "unverified", UNINDEXED[corpus], chunk_id=chunk_id, quote=quote)
    chunk = store.chunk(corpus, chunk_id)
    if chunk is None:
        return _result(corpus, page, "invalid", f"Passage {chunk_id} not found", chunk_id=chunk_id)
    found = _locate(chunk.text, quote)
    if found is None:
        reason = f"Quote not found in {page_label(corpus, chunk.page)}"
        return _result(corpus, chunk.page, "invalid", reason, chunk_id=chunk_id)
    return _verified(chunk, quote, chunk.start + found[0], chunk.start + found[1])


def resolve(store: "Store", citation: Citation) -> ResolvedCitation:
    """Checks a citation against the indexed text.

    A corpus that isn't indexed gives `unverified`. A missing page, passage, or quote gives `invalid`.
    """
    corpus, page = citation.corpus, citation.page
    if corpus == "dis" and isinstance(page, str) and is_number(page):
        page = int(page)
    label = page_label(corpus, page)
    if store.spec_page_count(corpus) == 0:
        return _result(corpus, page, "unverified", UNINDEXED[corpus])
    text = store.spec_page(corpus, page)
    if text is None:
        return _result(corpus, page, "invalid", f"{label} not found")
    if citation.passage is not None:
        chunk_id = chunk_id_for(page, citation.passage)
        if not citation.quote:
            chunk = store.chunk(corpus, chunk_id)
            if chunk is None:
                return _result(corpus, page, "invalid", f"Passage {citation.passage} not found in {label}")
            return _verified(chunk, chunk.text, chunk.start, chunk.end)
        return cite_chunk(store, corpus, chunk_id, citation.quote)
    assert citation.quote is not None
    found = _locate(text, citation.quote)
    if found is None:
        return _result(corpus, page, "invalid", f"Quote not found in {label}")
    start, end = found
    chunk = next((c for c in store.chunks_on_page(corpus, page) if c.start <= start < c.end), None)
    return _result(
        corpus,
        page,
        "verified",
        "Quote found",
        chunk_id=chunk.chunk_id if chunk else None,
        quote=citation.quote,
        start=start,
        end=end,
    )


def rule_citations(store: "Store", rule: "Rule") -> list[ResolvedCitation]:
    """Checks each of `rule`'s citations against the indexed text."""
    return [resolve(store, c) for c in rule.citations]
