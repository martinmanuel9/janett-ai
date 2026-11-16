"""Index the licensed IEEE 1278.1 PDF for keyword search. The PDF is optional and never committed."""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader

from janett_ai.core.store import Store

_META_KEY = "spec_sha256"
_MAX_CHARS = 1500


@dataclass(frozen=True)
class SpecExcerpt:
    """A passage of the standard: a 1-based page number and its text."""

    page: int
    text: str


def index_pdf(store: Store, path: Path) -> int:
    """Indexes one row per page and returns the page count. Skips the rewrite when the file is unchanged."""
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    if store.get_meta(_META_KEY) == digest and (count := store.spec_page_count()):
        return count
    reader = PdfReader(str(path))
    pages = [(i, page.extract_text() or "") for i, page in enumerate(reader.pages, start=1)]
    store.replace_spec_pages(pages)
    store.set_meta(_META_KEY, digest)
    return len(pages)


def spec_indexed(store: Store) -> bool:
    """Returns True once a PDF has been indexed."""
    return store.spec_page_count() > 0


def search(store: Store, query: str, k: int = 5) -> list[SpecExcerpt]:
    """Returns up to `k` pages that match any word of `query`, best match first."""
    words = re.findall(r"[A-Za-z0-9]+", query)
    if not words:
        return []
    match = " OR ".join(f'"{w}"' for w in words)
    return [SpecExcerpt(page, text[:_MAX_CHARS]) for page, text in store.search_spec(match, k)]
