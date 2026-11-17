import sqlite3

import pytest

from janett_ai.core.spec import SpecExcerpt, index_pdf, index_rfcs, search, spec_indexed
from janett_ai.core.store import Store
from tests.fixtures.pdf import make_pdf


def _two_page_pdf(tmp_path):
    path = tmp_path / "two_pages.pdf"
    path.write_bytes(make_pdf(["entity state basics", "the protocol family field"]))
    return path


def test_index_and_search(tmp_path):
    store = Store(tmp_path / "db")
    assert index_pdf(store, _two_page_pdf(tmp_path)) == 2
    assert spec_indexed(store)
    hits = search(store, "protocol family")
    assert hits[0] == SpecExcerpt(page=2, text="the protocol family field")


def test_search_punctuation_and_empty(tmp_path):
    store = Store(tmp_path / "db")
    index_pdf(store, _two_page_pdf(tmp_path))
    assert search(store, 'protocol" OR (family*: ') != []
    assert search(store, "") == []
    assert search(store, "?!") == []


def test_reindex_skipped(tmp_path, monkeypatch):
    store = Store(tmp_path / "db")
    path = _two_page_pdf(tmp_path)
    assert index_pdf(store, path) == 2
    assert store.get_meta("spec_sha256")

    def boom(*args, **kwargs):
        raise AssertionError("replace_spec_pages called on an unchanged file")

    monkeypatch.setattr(Store, "replace_spec_pages", boom)
    assert index_pdf(store, path) == 2


def test_not_indexed(tmp_path):
    store = Store(tmp_path / "db")
    assert spec_indexed(store) is False
    assert search(store, "protocol") == []


def test_text_cut_to_1500(tmp_path):
    store = Store(tmp_path / "db")
    path = tmp_path / "long.pdf"
    path.write_bytes(make_pdf(["alpha " * 400]))
    index_pdf(store, path)
    assert len(search(store, "alpha")[0].text) == 1500


def test_index_rfcs_splits_sections_and_searches_the_ipv6_corpus(tmp_path):
    store = Store(tmp_path / "db")
    count = index_rfcs(store)
    assert count > 40
    hits = search(store, "Hop Limit", corpus="ipv6")
    assert hits and all(isinstance(h.page, str) and h.page.startswith(("8200 §", "4291 §")) for h in hits)
    assert any(h.page.startswith("8200 §") for h in hits)
    assert search(store, "Hop Limit", corpus="dis") == []


def test_corpora_count_and_reindex_independently(tmp_path, monkeypatch):
    store = Store(tmp_path / "db")
    assert index_pdf(store, _two_page_pdf(tmp_path)) == 2
    rfc_sections = index_rfcs(store)
    assert spec_indexed(store)
    assert store.spec_page_count("dis") == 2
    assert store.spec_page_count("ipv6") == rfc_sections
    # Indexing the RFCs didn't make the DIS PDF skip its work, or the reverse.
    assert search(store, "protocol family")[0].page == 2
    monkeypatch.setattr(Store, "replace_spec_pages", lambda *a, **k: pytest.fail("reindexed"))
    assert index_rfcs(store) == rfc_sections
    assert index_pdf(store, _two_page_pdf(tmp_path)) == 2


def test_rfcs_alone_do_not_count_as_the_dis_spec(tmp_path):
    store = Store(tmp_path / "db")
    index_rfcs(store)
    assert spec_indexed(store) is False


def test_old_spec_table_is_recreated_and_both_corpora_reindex(tmp_path):
    path = tmp_path / "db"
    store = Store(path)
    index_pdf(store, _two_page_pdf(tmp_path))
    index_rfcs(store)
    store.close()
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE spec_pages")
    conn.execute("CREATE VIRTUAL TABLE spec_pages USING fts5(page UNINDEXED, text)")
    conn.execute("INSERT INTO spec_pages (page, text) VALUES (1, 'stale')")
    conn.commit()
    conn.close()
    store = Store(path)
    assert store.spec_page_count("dis") == 0 and store.spec_page_count("ipv6") == 0
    assert store.get_meta("spec_sha256") is None and store.get_meta("rfc_sha256") is None
    assert index_pdf(store, _two_page_pdf(tmp_path)) == 2
    assert index_rfcs(store) > 40
