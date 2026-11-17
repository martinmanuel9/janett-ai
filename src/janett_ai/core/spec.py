"""Index the specifications for keyword search.

The licensed IEEE 1278.1 PDF is optional and never committed. It is the `dis` corpus.
RFC 8200 and RFC 4291 ship with the package. They are the `ipv6` corpus.
"""

import hashlib
import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Literal

from pypdf import PdfReader

from janett_ai.core.chunks import index_chunks
from janett_ai.core.store import Store

_META_KEY = "spec_sha256"
_RFC_META_KEY = "rfc_sha256"
_RFCS = ("rfc8200.txt", "rfc4291.txt")
_SECTION = re.compile(r"^(\d+(?:\.\d+)*)\.\s+\S", re.MULTILINE)
_FOOTER = re.compile(r"^.*\[Page \d+\]\s*$|^RFC \d+.*\d{4}\s*$", re.MULTILINE)
_MAX_CHARS = 1500


@dataclass(frozen=True)
class SpecExcerpt:
    """A passage of a specification: a DIS page number or an RFC section label such as `"8200 §3"`, and its text."""

    page: int | str
    text: str


def index_pdf(store: Store, path: Path) -> int:
    """Indexes one row per page and returns the page count. Skips the rewrite when the file is unchanged."""
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    if store.get_meta(_META_KEY) == digest and (count := store.spec_page_count("dis")):
        if not store.chunk_count("dis"):
            index_chunks(store, "dis")
        return count
    reader = PdfReader(str(path))
    pages = [(i, page.extract_text() or "") for i, page in enumerate(reader.pages, start=1)]
    store.replace_spec_pages(pages, "dis")
    index_chunks(store, "dis")
    store.set_meta(_META_KEY, digest)
    return len(pages)


def _rfc_sections(number: str, text: str) -> list[tuple[str, str]]:
    """Splits one RFC into (label, text) rows, one per numbered section. The front matter has no row."""
    text = _FOOTER.sub("", text)
    starts = list(_SECTION.finditer(text))
    sections = []
    for current, following in zip(starts, [*starts[1:], None], strict=True):
        body = text[current.start() : following.start() if following else len(text)]
        sections.append((f"{number} §{current.group(1)}", re.sub(r"\n{3,}", "\n\n", body).strip()))
    return sections


def index_rfcs(store: Store) -> int:
    """Indexes the bundled RFCs, one row per numbered section, and returns the section count.

    Skips the rewrite when the files are unchanged.
    """
    root = resources.files("janett_ai.core").joinpath("data/rfc")
    texts = {name: root.joinpath(name).read_text(encoding="utf-8") for name in _RFCS}
    digest = hashlib.sha256("".join(texts[name] for name in _RFCS).encode()).hexdigest()
    if store.get_meta(_RFC_META_KEY) == digest and (count := store.spec_page_count("ipv6")):
        if not store.chunk_count("ipv6"):
            index_chunks(store, "ipv6")
        return count
    rows = [row for name in _RFCS for row in _rfc_sections(name.removeprefix("rfc").removesuffix(".txt"), texts[name])]
    store.replace_spec_pages(rows, "ipv6")
    index_chunks(store, "ipv6")
    store.set_meta(_RFC_META_KEY, digest)
    return len(rows)


def spec_indexed(store: Store) -> bool:
    """Returns True once the DIS PDF has been indexed. The RFCs don't count."""
    return store.spec_page_count("dis") > 0


def search(store: Store, query: str, k: int = 5, corpus: Literal["dis", "ipv6"] = "dis") -> list[SpecExcerpt]:
    """Returns up to `k` pages of `corpus` that match any word of `query`, best match first."""
    words = re.findall(r"[A-Za-z0-9]+", query)
    if not words:
        return []
    match = " OR ".join(f'"{w}"' for w in words)
    return [SpecExcerpt(page, text[:_MAX_CHARS]) for page, text in store.search_spec(match, k, corpus)]
