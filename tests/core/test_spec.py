from janett_ai.core.spec import SpecExcerpt, index_pdf, search, spec_indexed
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
