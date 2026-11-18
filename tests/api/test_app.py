import importlib
import struct
import sys
import threading
import time

import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from janett_ai.api.app import create_app
from janett_ai.core.citations import Citation
from janett_ai.core.generate import FAULTS
from janett_ai.core.provider import FakeChatProvider, FakeProvider, ProviderError
from janett_ai.core.records import FIELDS, fields_for
from janett_ai.core.score import Finding
from janett_ai.core.spec import index_rfcs
from tests.agent_turns import call, expect, finish, happy_turns, index_invented_spec

KEY = {"X-API-Key": "secret"}
MODELS = [{"id": "fake:m", "label": "Fake", "default": True}]


def _rule(rule_id="AI-UC1.5-tei", **over):
    base = {
        "id": rule_id,
        "title": "TEI is 0 or 1",
        "cites": ["UC1.5"],
        "applies_to": [1],
        "kind": "field",
        "params": {"field": "status_tei", "op": "in", "value": [0, 1]},
    }
    return {**base, **over}


def _bad():
    return _rule(params={"field": "no_such_field", "op": "eq", "value": 1})


CRITIQUE = {"verdict": "accept", "remarks": ["fine"]}


@pytest.fixture
def make(make_store):
    def build(responses=(), manifest=frozenset(), chat=None):
        store = make_store()
        provider = FakeProvider(list(responses))
        fake = chat if chat is not None else FakeChatProvider([])
        app = create_app(
            store,
            provider,
            "secret",
            set(manifest),
            chat_provider=lambda _id: fake,
            models=lambda: MODELS,
        )
        client = TestClient(app, headers=KEY)
        client.provider = provider
        client.store = store
        return client

    return build


def _generate(client, **body):
    r = client.post("/captures/generate", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _run(client, capture_id):
    r = client.post("/runs", json={"capture_id": capture_id})
    assert r.status_code == 200, r.text
    return r.json()


def test_requires_key(make):
    client = make()
    bare = TestClient(client.app)
    assert bare.get("/health").status_code == 401
    assert bare.get("/health", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/health").status_code == 200


def test_health_without_spec(make):
    body = make().get("/health").json()
    assert (
        body["status"] == "ok" and body["ok"] is True and body["spec_indexed"] is False and body["llm"] == "fake:fake"
    )


def test_requirements(make):
    rows = make(manifest={"UC1.5"}).get("/requirements").json()
    by_id = {r["id"]: r for r in rows}
    assert by_id["UC1.4"]["approved_rules"] == ["SEED-LENGTH"]
    assert by_id["UC1.5"]["covered_by_janett"] is True
    assert by_id["UC1.4"]["covered_by_janett"] is False


def test_generate_then_run(make):
    client = make()
    cap = _generate(client, faults=["bad_length"])
    assert cap["planted"][0]["fault"] == "bad_length"
    run = _run(client, cap["id"])
    verdicts = {v["rule_id"]: v for v in run["verdicts"]}
    assert verdicts["SEED-LENGTH"]["outcome"] == "fail"
    (row,) = [s for s in run["score"] if s["requirement"] == "UC1.4"]
    assert row["detected"] == row["planted"] == 1
    assert client.get(f"/runs/{run['id']}").json()["verdicts"] == run["verdicts"]


def test_run_without_planted_has_no_score(make):
    client = make()
    pcap = client.get(f"/captures/{_generate(client)['id']}/pcap").content
    uploaded = client.post("/captures", files={"file": ("a.pcap", pcap)}).json()
    assert "score" not in _run(client, uploaded["id"])


def test_all_faults_demo(make):
    client = make()
    cap = _generate(client, faults=list(FAULTS))
    run = _run(client, cap["id"])
    score = {s["requirement"]: s for s in run["score"]}
    for req in ("UC1.1", "UC1.2", "UC1.3", "UC1.4", "UC2.1", "UC2.2"):
        assert score[req]["detected"] == score[req]["planted"] > 0, req
    for req in ("UC1.1", "UC1.2", "UC1.3", "UC1.4", "UC2.2"):
        assert score[req]["false_alarms"] == 0, req
    assert score["UC1.5"]["detected"] == 0


def test_upload_and_download(make):
    client = make()
    cap = _generate(client, faults=[])
    pcap = client.get(f"/captures/{cap['id']}/pcap").content
    r = client.post("/captures", files={"file": ("a.pcap", pcap)})
    assert r.status_code == 200
    assert r.json()["datagrams"] == cap["datagrams"]
    assert r.json()["skipped_frames"] == 0
    assert [c["name"] for c in client.get("/captures").json()][-1] == "a.pcap"
    assert client.get(f"/captures/{r.json()['id']}/pcap").content == pcap


def test_capture_listing_never_parses_capture_bytes(make, monkeypatch):
    client = make()
    dis = _generate(client, seed=1)
    hello = client.post("/captures/hello-world/IP6.1").json()

    def refuse(*_args, **_kwargs):
        raise AssertionError("GET /captures parsed a capture")

    for name in ("read_pcap", "capture_records", "ipv6_records", "ipv6_csv_records"):
        monkeypatch.setattr(f"janett_ai.api.app.{name}", refuse)
    monkeypatch.setattr(client.store, "capture_row", refuse)
    items = {c["id"]: c for c in client.get("/captures").json()}
    assert items[dis["id"]]["packets"] == dis["packets"] > 0
    assert items[hello["id"]]["packets"] == hello["packets"] > 0


def test_startup_counts_packets_of_captures_stored_without_a_count(make, caplog):
    client = make()
    dis = _generate(client, seed=1)
    store = client.store
    pcap = store.capture_row(dis["id"])["pcap"]
    old = store.add_capture("old", pcap, None)  # as a slice 3 row: no count
    broken = store.add_capture("broken", b"not a pcap", None)
    assert store.uncounted_captures() == [old, broken]
    app = create_app(store, FakeProvider([]), "secret", set(), models=lambda: MODELS)
    items = {c["id"]: c for c in TestClient(app, headers=KEY).get("/captures").json()}
    assert items[old]["packets"] == dis["packets"]
    assert items[broken]["packets"] == 0
    assert "can't be read" in caplog.text
    assert store.uncounted_captures() == []


def test_upload_pcapng(make):
    r = make().post("/captures", files={"file": ("a.pcapng", b"\x0a\x0d\x0d\x0a" + b"\0" * 40)})
    assert r.status_code == 422
    assert "pcapng" in r.text


def test_upload_too_large(make, monkeypatch):
    monkeypatch.setattr("janett_ai.api.app.MAX_UPLOAD_BYTES", 10)
    r = make().post("/captures", files={"file": ("a.pcap", b"x" * 11)})
    assert r.status_code == 413


def test_unknown_ids_are_404(make):
    client = make()
    assert client.get("/captures/99/pcap").status_code == 404
    assert client.post("/runs", json={"capture_id": 99}).status_code == 404
    assert client.get("/runs/99").status_code == 404
    assert client.get("/runs/99/export.csv").status_code == 404
    assert client.post("/requirements/NOPE/draft").status_code == 404
    assert client.post("/rules/NOPE/1/approve").status_code == 404
    assert client.post("/runs/99/verdicts/SEED-LENGTH/explain").status_code == 404


def test_draft_stores_rule_with_critique(make):
    client = make([{"rules": [_rule()]}, CRITIQUE])
    r = client.post("/requirements/UC1.5/draft")
    assert r.status_code == 200
    (item,) = r.json()
    assert item["rule"]["id"] == "AI-UC1.5-tei"
    assert item["critique"] == CRITIQUE
    assert item["critique_error"] is None
    (stored,) = client.get("/rules", params={"status": "draft"}).json()
    assert stored["critiques"] == [CRITIQUE]


def test_draft_critique_failure_keeps_draft(make):
    client = make([{"rules": [_rule()]}, "garbage"])
    (item,) = client.post("/requirements/UC1.5/draft").json()
    assert item["critique"] is None
    assert item["critique_error"]
    assert len(client.get("/rules", params={"status": "draft"}).json()) == 1


def test_draft_bad_output(make):
    client = make([{"rules": [_bad()]}, {"rules": [_bad()]}])
    r = client.post("/requirements/UC1.5/draft")
    assert r.status_code == 502
    assert r.json()["errors"]
    assert len(r.json()["raw"]) == 2
    assert client.get("/rules", params={"status": "draft"}).json() == []


def test_draft_ipv6_stores_an_ipv6_rule(make):
    # The model omits "protocol" and uses a field both protocols share.
    item = {"id": "AI-IP6.3-src", "title": "t", "cites": ["IP6.3"], "applies_to": None, "kind": "field",
            "params": {"field": "src", "op": "ne", "value": "::"}}  # fmt: skip
    client = make([{"rules": [item]}, CRITIQUE])
    r = client.post("/requirements/IP6.3/draft")
    assert r.status_code == 200
    assert r.json()[0]["rule"]["protocol"] == "ipv6"
    (stored,) = client.get("/rules", params={"status": "draft"}).json()
    assert (stored["protocol"], stored["cites"]) == ("ipv6", ["IP6.3"])
    assert client.get("/rules", params={"status": "draft", "protocol": "dis"}).json() == []


def test_draft_covered(make):
    client = make(manifest={"UC1.5"})
    assert client.post("/requirements/UC1.5/draft").status_code == 409


def test_draft_later(make):
    assert make().post("/requirements/UC2.3/draft").status_code == 409


def test_draft_uses_spec_excerpts(make):
    client = make([{"rules": [_rule()]}, CRITIQUE])
    client.post("/requirements/UC1.5/draft")
    assert len(client.provider.calls) == 2


def test_edit_keeps_an_ipv6_rules_protocol(make):
    client = make()
    (rule,) = [r for r in client.get("/rules", params={"protocol": "ipv6"}).json() if r["cites"] == ["IP6.2"]][:1]
    body = {k: rule[k] for k in ("id", "title", "cites", "applies_to", "kind", "params")}  # no "protocol"
    r = client.put(f"/rules/{rule['id']}/{rule['version']}", json={**body, "title": "renamed"})
    assert r.status_code == 200
    assert (r.json()["protocol"], r.json()["title"]) == ("ipv6", "renamed")
    r = client.put(f"/rules/{rule['id']}/{rule['version']}", json={**body, "protocol": "dis"})
    assert r.status_code == 422
    assert "can't change its protocol" in r.text
    r = client.put(f"/rules/{rule['id']}/{rule['version']}", json={**body, "kind": "nope"})
    assert r.status_code == 422


def test_approve_twice(make):
    client = make([{"rules": [_rule()]}, CRITIQUE])
    client.post("/requirements/UC1.5/draft")
    assert client.post("/rules/AI-UC1.5-tei/1/approve").status_code == 409  # skips review
    assert client.post("/rules/AI-UC1.5-tei/1/review").json()["status"] == "reviewed"
    assert client.post("/rules/AI-UC1.5-tei/1/approve").json()["status"] == "approved"
    assert client.post("/rules/AI-UC1.5-tei/1/approve").status_code == 409


def test_edit_approved_makes_new_version(make):
    client = make()
    body = _rule("SEED-LENGTH", title="renamed", cites=["UC1.4"], applies_to=None)
    body["params"] = {"left": "length", "right": "datagram_length"}
    body["kind"] = "cross_field"
    r = client.put("/rules/SEED-LENGTH/1", json=body)
    assert r.status_code == 200
    assert (r.json()["version"], r.json()["status"], r.json()["title"]) == (2, "draft", "renamed")
    assert client.put("/rules/SEED-LENGTH/9", json=body).status_code == 404


def test_edit_rejects_invalid_rule(make):
    assert make().put("/rules/SEED-LENGTH/1", json=_bad()).status_code == 422


def test_put_rule_keeps_citations(make):
    client = make()
    (seed,) = [r for r in client.get("/rules").json() if r["id"] == "SEED6-HOP-LIMIT"]
    body = {k: seed[k] for k in ("id", "title", "cites", "applies_to", "kind", "params")}
    kept = client.put("/rules/SEED6-HOP-LIMIT/1", json={**body, "title": "renamed"}).json()
    assert kept["citations"] == seed["citations"] and kept["citations"]
    assert [c["status"] for c in kept["resolved_citations"]] == ["unverified"]
    index_rfcs(client.store)
    quote = "Decremented by 1 by each node that forwards the packet."
    new = [{"corpus": "ipv6", "page": "8200 §3", "quote": quote}]
    r = client.put(f"/rules/SEED6-HOP-LIMIT/{kept['version']}", json={**body, "citations": new})
    assert r.status_code == 200, r.text
    assert [c["quote"] for c in r.json()["citations"]] == [quote]
    assert [c["status"] for c in r.json()["resolved_citations"]] == ["verified"]
    bad = [{"corpus": "ipv6", "page": "8200 §3", "quote": "Not in the RFC."}]
    r = client.put(f"/rules/SEED6-HOP-LIMIT/{kept['version']}", json={**body, "citations": bad})
    assert r.status_code == 422
    assert "Quote not found in RFC 8200 §3" in r.text


def test_title_only_edit_keeps_a_citation_that_no_longer_verifies(make):
    client = make()
    index_rfcs(client.store)
    (seed,) = [r for r in client.get("/rules").json() if r["id"] == "SEED6-HOP-LIMIT"]
    body = {k: seed[k] for k in ("id", "title", "cites", "applies_to", "kind", "params")}
    stale = {"corpus": "ipv6", "page": "8200 §3", "quote": "A sentence the RFC no longer has."}
    rule = next(r for r in client.store.rules() if r.id == "SEED6-HOP-LIMIT")
    client.store.edit_rule("SEED6-HOP-LIMIT", 1, rule.model_copy(update={"citations": [Citation(**stale)]}))
    (draft,) = [r for r in client.get("/rules").json() if r["id"] == "SEED6-HOP-LIMIT" and r["version"] == 2]
    assert [c["status"] for c in draft["resolved_citations"]] == ["invalid"]
    r = client.put("/rules/SEED6-HOP-LIMIT/2", json={**body, "title": "renamed"})
    assert r.status_code == 200, r.text
    assert (r.json()["title"], r.json()["citations"]) == ("renamed", [{**stale, "passage": None}])


def test_rules_carry_resolved_citations(make):
    client = make()
    index_rfcs(client.store)
    rules = {r["id"]: r for r in client.get("/rules").json()}
    (hop,) = rules["SEED6-HOP-LIMIT"]["resolved_citations"]
    assert (hop["status"], hop["label"]) == ("verified", "RFC 8200 §3")
    (length,) = rules["SEED-LENGTH"]["resolved_citations"]
    assert (length["status"], length["reason"]) == ("unverified", "Quote needs the DIS spec")


def test_spec_page_endpoint(make):
    client = make()
    assert client.get("/spec/ipv6/pages/8200%20%C2%A73").status_code == 404
    index_rfcs(client.store)
    body = client.get("/spec/ipv6/pages/8200%20%C2%A73").json()
    assert (body["corpus"], body["page"], body["label"]) == ("ipv6", "8200 §3", "RFC 8200 §3")
    assert "Hop Limit" in body["text"]
    assert client.get("/spec/ipv6/pages/8200%20%C2%A799").status_code == 404
    assert client.get("/spec/dis/pages/1").status_code == 404
    assert client.get("/spec/dis/pages/x").status_code == 404
    assert client.get("/spec/dis/pages/%C2%B2").status_code == 404
    assert client.get("/spec/other/pages/1").status_code in (404, 422)
    client.store.replace_spec_pages([(3, "Invented page text.")], "dis")
    assert client.get("/spec/dis/pages/3").json() == {
        "corpus": "dis",
        "page": 3,
        "label": "DIS p. 3",
        "text": "Invented page text.",
    }


def test_agent_run_proposed_rules_carry_resolved_citations(make):
    client = make(chat=FakeChatProvider([expect(), *happy_turns()]))
    capture_id = _generate(client, faults=["bad_length"])["id"]
    run = _wait_agent(client, _start_agent(client, capture_id).json()["id"])
    (rule,) = run["proposed"]
    assert [(c["status"], c["reason"]) for c in rule["resolved_citations"]] == [
        ("unverified", "Quote needs the DIS spec")
    ]
    (finding,) = run["findings"]
    assert (finding["status"], finding["reason"]) == ("inconclusive", "Quote needs the DIS spec")
    (row,) = run["score"]
    assert (row["planted"], row["detected"], row["inconclusive"]) == (0, 0, len(finding["packets"]))


def test_export_csv(make):
    client = make()
    run = _run(client, _generate(client, faults=["bad_length"])["id"])
    r = client.get(f"/runs/{run['id']}/export.csv")
    assert r.headers["content-type"].startswith("text/csv")
    lines = r.text.splitlines()
    assert lines[0].startswith("rule_id,version,cites,outcome")
    assert any(line.startswith("SEED-LENGTH,1,UC1.4,fail") for line in lines)


def test_export_json(make):
    client = make()
    run = _run(client, _generate(client, faults=["bad_length"])["id"])
    rows = {r["rule_id"]: r for r in client.get(f"/runs/{run['id']}/export.json").json()}
    assert rows["SEED-LENGTH"]["cites"] == ["UC1.4"]
    assert rows["SEED-LENGTH"]["explanation"] is None


def test_explain_caches(make):
    client = make([{"explanation": "length is wrong"}])
    run = _run(client, _generate(client, faults=["bad_length"])["id"])
    url = f"/runs/{run['id']}/verdicts/SEED-LENGTH/explain"
    assert client.post(url).json() == {"rule_id": "SEED-LENGTH", "explanation": "length is wrong"}
    assert client.post(url).json()["explanation"] == "length is wrong"
    assert len(client.provider.calls) == 1
    verdicts = {v["rule_id"]: v for v in client.get(f"/runs/{run['id']}").json()["verdicts"]}
    assert verdicts["SEED-LENGTH"]["explanation"] == "length is wrong"


def test_explain_passing_verdict(make):
    client = make()
    run = _run(client, _generate(client, faults=["bad_length"])["id"])
    assert client.post(f"/runs/{run['id']}/verdicts/SEED-EXERCISE/explain").status_code == 400
    assert client.post(f"/runs/{run['id']}/verdicts/NOPE/explain").status_code == 404


def test_explain_provider_error(make):
    client = make(["garbage"])
    run = _run(client, _generate(client, faults=["bad_length"])["id"])
    assert client.post(f"/runs/{run['id']}/verdicts/SEED-LENGTH/explain").status_code == 502


def _database_url(make_store, pg_conninfo) -> str:
    """Returns a `JANETT_DATABASE_URL` for a fresh, migrated schema, as `main.py` reads it."""
    store = make_store(seed=False)
    return make_conninfo(pg_conninfo, options=f"-c search_path={store.search_path}")


def test_app_refuses_without_key(monkeypatch):
    monkeypatch.delenv("JANETT_API_KEY", raising=False)
    sys.modules.pop("janett_ai.api.main", None)
    with pytest.raises(RuntimeError):
        importlib.import_module("janett_ai.api.main")


def test_main_builds_app_from_env(monkeypatch, tmp_path, make_store, pg_conninfo):
    monkeypatch.setenv("JANETT_API_KEY", "k")
    monkeypatch.setenv("JANETT_DATABASE_URL", _database_url(make_store, pg_conninfo))
    monkeypatch.setenv("JANETT_SPEC_PDF", str(tmp_path / "missing.pdf"))
    sys.modules.pop("janett_ai.api.main", None)
    main = importlib.import_module("janett_ai.api.main")
    try:
        assert TestClient(main.app).get("/health", headers={"X-API-Key": "k"}).json()["spec_indexed"] is False
    finally:
        main._store.close()
        sys.modules.pop("janett_ai.api.main", None)


def test_main_survives_unreadable_spec(monkeypatch, tmp_path, make_store, pg_conninfo):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    monkeypatch.setenv("JANETT_API_KEY", "k")
    monkeypatch.setenv("JANETT_DATABASE_URL", _database_url(make_store, pg_conninfo))
    monkeypatch.setenv("JANETT_SPEC_PDF", str(bad))
    sys.modules.pop("janett_ai.api.main", None)
    main = importlib.import_module("janett_ai.api.main")
    try:
        with TestClient(main.app, headers={"X-API-Key": "k"}) as client:
            assert client.get("/health").json()["spec_indexed"] is False
            threads = [t for t in threading.enumerate() if t.name == "spec-index"]
            for t in threads:
                t.join(5)
            assert client.get("/health").json()["spec_indexed"] is False
    finally:
        main._store.close()
        sys.modules.pop("janett_ai.api.main", None)


@pytest.mark.parametrize("path", ["/openapi.json", "/docs", "/redoc"])
def test_schema_and_docs_not_public(make, path):
    client = make()
    assert TestClient(client.app).get(path).status_code != 200
    assert client.get(path).status_code != 200


def test_get_run_returns_score(make):
    client = make()
    run = _run(client, _generate(client, faults=["bad_length"])["id"])
    fetched = client.get(f"/runs/{run['id']}").json()
    assert fetched["score"] == run["score"]
    assert any(s["requirement"] == "UC1.4" and s["detected"] == 1 for s in fetched["score"])


def test_get_run_uploaded_has_no_score(make):
    client = make()
    pcap = client.get(f"/captures/{_generate(client)['id']}/pcap").content
    uploaded = client.post("/captures", files={"file": ("a.pcap", pcap)}).json()
    run = _run(client, uploaded["id"])
    assert "score" not in client.get(f"/runs/{run['id']}").json()


def test_list_runs_newest_first(make):
    client = make()
    assert client.get("/runs").json() == []
    cap = _generate(client)["id"]
    first, second = _run(client, cap)["id"], _run(client, cap)["id"]
    rows = client.get("/runs").json()
    assert [r["id"] for r in rows] == [second, first]
    assert set(rows[0]) == {"id", "capture_id", "created"}
    assert rows[0]["capture_id"] == cap


def _mixed_pcap(client) -> bytes:
    """A clean generated capture with mDNS and NTP datagrams appended."""
    from janett_ai.core.capture import Datagram, read_pcap, write_pcap

    dis = read_pcap(client.get(f"/captures/{_generate(client)['id']}/pcap").content).datagrams
    noise = [
        Datagram(0, dis[-1].ts_ns + 1, "10.0.0.50:5353", "224.0.0.251:5353", b"\x00\x00\x84\x00" + b"\x01" * 60),
        Datagram(0, dis[-1].ts_ns + 2, "10.0.0.51:123", "10.0.0.52:123", b"\x23" + b"\x02" * 47),
    ]
    merged = [*noise[:1], *dis, *noise[1:]]
    return write_pcap([Datagram(i, d.ts_ns, d.src, d.dst, d.payload) for i, d in enumerate(merged)])


def test_upload_mixed_capture_reports_non_dis_and_passes(make):
    client = make()
    r = client.post("/captures", files={"file": ("mixed.pcap", _mixed_pcap(client))})
    assert r.status_code == 200, r.text
    assert r.json()["non_dis"] == 2
    assert r.json()["datagrams"] == 40
    assert r.json()["skipped_frames"] == 0
    run = _run(client, r.json()["id"])
    assert [v["rule_id"] for v in run["verdicts"] if v["outcome"] != "pass"] == []


def test_dis_ports_are_configurable(store):
    client = TestClient(create_app(store, FakeProvider([]), "secret", set(), dis_ports=frozenset({4000})), headers=KEY)
    pcap = _mixed_pcap(client)
    body = client.post("/captures", files={"file": ("mixed.pcap", pcap)}).json()
    assert (body["datagrams"], body["non_dis"]) == (0, 42)


def test_main_reads_dis_ports(monkeypatch):
    monkeypatch.setenv("JANETT_API_KEY", "k")
    monkeypatch.setenv("JANETT_DIS_PORTS", "nope")
    sys.modules.pop("janett_ai.api.main", None)
    with pytest.raises(ValueError, match="JANETT_DIS_PORTS"):
        importlib.import_module("janett_ai.api.main")
    sys.modules.pop("janett_ai.api.main", None)


def test_retire_rule(make):
    client = make([{"rules": [_rule()]}, CRITIQUE])
    client.post("/requirements/UC1.5/draft")
    assert client.post("/rules/AI-UC1.5-tei/1/retire").status_code == 409  # draft
    client.post("/rules/AI-UC1.5-tei/1/review")
    assert client.post("/rules/AI-UC1.5-tei/1/retire").status_code == 409  # reviewed
    client.post("/rules/AI-UC1.5-tei/1/approve")
    r = client.post("/rules/AI-UC1.5-tei/1/retire")
    assert r.status_code == 200 and r.json()["status"] == "retired"
    assert client.post("/rules/AI-UC1.5-tei/1/retire").status_code == 409
    assert client.post("/rules/NOPE/1/retire").status_code == 404


def test_retired_rule_leaves_runs(make):
    client = make()
    assert client.post("/rules/SEED-LENGTH/1/retire").status_code == 200
    run = _run(client, _generate(client, faults=["bad_length"])["id"])
    assert "SEED-LENGTH" not in {v["rule_id"] for v in run["verdicts"]}
    by_id = {r["id"]: r for r in client.get("/requirements").json()}
    assert by_id["UC1.4"]["approved_rules"] == []


@pytest.mark.parametrize(
    "params",
    [
        {"field": "src", "op": "range", "value": [0, 5]},
        {"field": "src", "op": "eq", "value": 7},
        {"field": "exercise_id", "op": "eq", "value": True},
        {"field": "exercise_id", "op": "in", "value": []},
    ],
)
def test_draft_rejects_mistyped_rules(make, params):
    bad = _rule(params=params)
    client = make([{"rules": [bad]}, {"rules": [bad]}])
    assert client.post("/requirements/UC1.5/draft").status_code == 502
    assert client.put("/rules/SEED-LENGTH/1", json=bad).status_code == 422


def test_draft_rejects_empty_applies_to(make):
    bad = _rule(applies_to=[])
    client = make([{"rules": [bad]}, {"rules": [bad]}])
    assert client.post("/requirements/UC1.5/draft").status_code == 502


def test_rule_that_raises_gives_error_verdict(make, monkeypatch):
    from janett_ai.core.rules.model import FieldParams

    client = make()
    store = client.store
    real = store.approved_rules

    def with_broken_rule(protocol):
        rules = real(protocol)
        broken = rules[0].model_copy(
            update={"id": "BROKEN", "params": FieldParams.model_construct(field="src", op="range", value=[0, 5])}
        )
        return [broken, *rules]

    monkeypatch.setattr(store, "approved_rules", with_broken_rule)
    r = client.post("/runs", json={"capture_id": _generate(client, faults=["bad_length"])["id"]})
    assert r.status_code == 200, r.text
    verdicts = {v["rule_id"]: v for v in r.json()["verdicts"]}
    assert verdicts["BROKEN"]["outcome"] == "error"
    assert "TypeError" in verdicts["BROKEN"]["detail"]
    assert verdicts["SEED-LENGTH"]["outcome"] == "fail"
    rows = {row["rule_id"]: row for row in client.get(f"/runs/{r.json()['id']}/export.json").json()}
    assert rows["BROKEN"]["outcome"] == "error"
    csv_text = client.get(f"/runs/{r.json()['id']}/export.csv").text
    assert any(line.startswith("BROKEN,1,,error,") for line in csv_text.splitlines())
    explain = client.post(f"/runs/{r.json()['id']}/verdicts/BROKEN/explain")
    assert explain.status_code == 400


def test_drafted_rule_cites_only_its_requirement(make):
    client = make([{"rules": [_rule("UC1.5 tei", cites=["IEEE 1278.1 5.2", "UC1.1"])]}, CRITIQUE])
    (item,) = client.post("/requirements/UC1.5/draft").json()
    assert item["rule"]["cites"] == ["UC1.5"]
    assert item["rule"]["id"] == "AI-UC1.5-tei"


def _wait_for(predicate, seconds=5.0):
    import time

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_spec_indexes_in_background(tmp_path, monkeypatch, store):
    release = threading.Event()
    started = threading.Event()

    def slow_index(store, path):
        started.set()
        assert release.wait(5)
        store.replace_spec_pages([(1, "entity state")])
        return 1

    monkeypatch.setattr("janett_ai.api.app.index_pdf", slow_index)
    store.replace_spec_pages([(1, "stale page from an earlier start")])
    app = create_app(store, FakeProvider([]), "secret", set(), spec_pdf=tmp_path / "spec.pdf")
    try:
        with TestClient(app, headers=KEY) as client:
            assert started.wait(5)
            r = client.get("/health")
            assert r.status_code == 200
            assert r.json()["spec_indexed"] is False  # still indexing
            release.set()
            assert _wait_for(lambda: client.get("/health").json()["spec_indexed"] is True)
    finally:
        release.set()


def test_spec_index_failure_is_logged_and_app_serves(tmp_path, monkeypatch, caplog, store):
    def broken_index(store, path):
        raise ValueError("not a pdf")

    monkeypatch.setattr("janett_ai.api.app.index_pdf", broken_index)
    app = create_app(store, FakeProvider([]), "secret", set(), spec_pdf=tmp_path / "spec.pdf")
    with TestClient(app, headers=KEY) as client:
        assert _wait_for(lambda: "could not index" in caplog.text)
        assert client.get("/health").json()["spec_indexed"] is False


class _SdkFailure:
    """A provider whose every call fails the way an LLM adapter reports an SDK exception."""

    name = "fake:sdk-failure"

    def complete_json(self, system, user, schema):
        from janett_ai.core.provider import ProviderError

        raise ProviderError(raw="overloaded", message="OverloadedError: overloaded")


def test_provider_error_message_reaches_502s(store):
    client = TestClient(create_app(store, _SdkFailure(), "secret", set()), headers=KEY)
    r = client.post("/requirements/UC1.5/draft")
    assert r.status_code == 502
    assert "OverloadedError: overloaded" in r.json()["errors"][0]
    run = _run(client, _generate(client, faults=["bad_length"])["id"])
    r = client.post(f"/runs/{run['id']}/verdicts/SEED-LENGTH/explain")
    assert r.status_code == 502
    assert r.json()["detail"] == "OverloadedError: overloaded"


def test_packets_lists_dis_records(make):
    client = make()
    r = client.get(f"/captures/{_generate(client)['id']}/packets")
    assert r.status_code == 200
    body = r.json()
    assert body["rows"][0]["index"] == 0
    assert all(set(row) == set(FIELDS) for row in body["rows"])
    assert body["truncated"] is False


def _planted_flag(client):
    cap = _generate(client, faults=["bad_length"])
    packets = client.store.capture(cap["id"])[2][0].packets
    return cap["id"], packets


def test_manual_review_is_scored(make):
    client = make()
    capture_id, packets = _planted_flag(client)
    flag = {"requirement": "UC1.4", "packets": packets}
    r = client.post(f"/captures/{capture_id}/manual-reviews", json={"seconds": 30, "flags": [flag]})
    assert r.status_code == 200, r.text
    row = next(s for s in r.json()["score"] if s["requirement"] == "UC1.4")
    assert row["recall"] == 1.0
    assert row["precision"] == 1.0
    review_id = r.json()["id"]
    assert client.get(f"/manual-reviews/{review_id}").json()["score"] == r.json()["score"]
    assert [x["id"] for x in client.get(f"/captures/{capture_id}/manual-reviews").json()] == [review_id]


@pytest.mark.parametrize("extra", [{"status": "inconclusive"}, {"reason": "Quote needs the DIS spec"}])
def test_manual_flags_are_always_confirmed(make, extra):
    client = make()
    capture_id, packets = _planted_flag(client)
    flag = {"requirement": "UC1.4", "packets": packets, **extra}
    r = client.post(f"/captures/{capture_id}/manual-reviews", json={"seconds": 30, "flags": [flag]})
    assert r.status_code == 422
    assert "always confirmed" in r.text
    assert client.get(f"/captures/{capture_id}/manual-reviews").json() == []


def test_manual_review_rejects_unknown_packet(make):
    client = make()
    capture_id, _ = _planted_flag(client)
    flag = {"requirement": "UC1.4", "packets": [10**6]}
    r = client.post(f"/captures/{capture_id}/manual-reviews", json={"seconds": 1, "flags": [flag]})
    assert r.status_code == 422
    assert str(10**6) in r.text


def test_manual_review_rejects_unknown_requirement(make):
    client = make()
    capture_id, packets = _planted_flag(client)
    flag = {"requirement": "UC9.9", "packets": packets}
    r = client.post(f"/captures/{capture_id}/manual-reviews", json={"seconds": 1, "flags": [flag]})
    assert r.status_code == 422
    assert "UC9.9" in r.text


def _verdict(packets, verdict="fail", reason="x", requirement="UC1.4", **extra):
    return {"requirement": requirement, "packets": packets, "verdict": verdict, "reason": reason, **extra}


def test_fail_needs_reason(make):
    client = make()
    capture_id, packets = _planted_flag(client)
    body = {"seconds": 1, "verdicts": [_verdict(packets, reason="   ")]}
    r = client.post(f"/captures/{capture_id}/manual-reviews", json=body)
    assert r.status_code == 422
    assert "A fail needs a reason." in r.text


def test_verdicts_round_trip_with_flags_and_score(make):
    client = make()
    capture_id, packets = _planted_flag(client)
    clean = next(i for i in range(50) if i not in packets)
    verdicts = [_verdict(packets, reason=" long ", field="length"), _verdict([clean], "pass", "")]
    r = client.post(f"/captures/{capture_id}/manual-reviews", json={"seconds": 3, "verdicts": verdicts})
    assert r.status_code == 200, r.text
    review = r.json()
    assert sorted(review["verdicts"], key=lambda v: v["verdict"]) == [
        {**_verdict(packets, reason="long", field="length")},
        {**_verdict([clean], "pass", ""), "field": None},
    ]
    assert review["flags"] == [
        {
            "requirement": "UC1.4",
            "packets": packets,
            "note": "long",
            "rule_id": None,
            "rule_version": None,
            "status": "confirmed",
            "reason": "",
        }
    ]
    row = next(s for s in review["score"] if s["requirement"] == "UC1.4")
    assert (row["recall"], row["passed_clean"], row["passed_faulty"]) == (1.0, 1, 0)
    assert client.get(f"/manual-reviews/{review['id']}").json() == review


def test_packet_outside_capture_422(make):
    client = make()
    capture_id, _ = _planted_flag(client)
    body = {"seconds": 1, "verdicts": [_verdict([10**6], "pass", "")]}
    r = client.post(f"/captures/{capture_id}/manual-reviews", json=body)
    assert r.status_code == 422 and str(10**6) in r.text


def test_unknown_field_422(make):
    client = make()
    capture_id, packets = _planted_flag(client)
    body = {"seconds": 1, "verdicts": [_verdict(packets, field="no_such_field")]}
    r = client.post(f"/captures/{capture_id}/manual-reviews", json=body)
    assert r.status_code == 422 and "no_such_field" in r.text


def test_duplicate_packet_verdict_422(make):
    client = make()
    capture_id, packets = _planted_flag(client)
    body = {"seconds": 1, "verdicts": [_verdict(packets), _verdict(packets[:1], "pass", "")]}
    r = client.post(f"/captures/{capture_id}/manual-reviews", json=body)
    assert r.status_code == 422 and "two verdicts" in r.text
    assert client.get(f"/captures/{capture_id}/manual-reviews").json() == []


def test_old_flags_body_still_works(make):
    client = make()
    capture_id, packets = _planted_flag(client)
    flag = {"requirement": "UC1.4", "packets": packets}
    r = client.post(f"/captures/{capture_id}/manual-reviews", json={"seconds": 1, "flags": [flag]})
    assert r.status_code == 200, r.text
    assert r.json()["verdicts"][0]["reason"] == "No reason recorded"
    assert r.json()["flags"][0]["packets"] == packets


def test_old_flags_overlapping_merge_into_one_fail(make):
    client = make()
    capture_id, packets = _planted_flag(client)
    flags = [
        {"requirement": "UC1.4", "packets": packets, "note": "a"},
        {"requirement": "UC1.4", "packets": packets[:1], "note": "   "},
    ]
    r = client.post(f"/captures/{capture_id}/manual-reviews", json={"seconds": 1, "flags": flags})
    assert r.status_code == 200, r.text
    by_packet = {v["packets"][0]: v["reason"] for v in r.json()["verdicts"] if len(v["packets"]) == 1}
    assert by_packet[packets[0]] == "a; No reason recorded"


def test_old_flag_with_blank_note_gets_a_default_reason(make):
    client = make()
    capture_id, packets = _planted_flag(client)
    flag = {"requirement": "UC1.4", "packets": packets, "note": "   "}
    r = client.post(f"/captures/{capture_id}/manual-reviews", json={"seconds": 1, "flags": [flag]})
    assert r.status_code == 200, r.text
    assert r.json()["verdicts"][0]["reason"] == "No reason recorded"


def test_compare_shows_manual_reason(make):
    client = make()
    capture_id, packets = _planted_flag(client)
    body = {"seconds": 1, "verdicts": [_verdict(packets, reason="wrong size")]}
    client.post(f"/captures/{capture_id}/manual-reviews", json=body)
    rows = client.get(f"/captures/{capture_id}/compare").json()["rows"]
    row = next(r for r in rows if r["requirement"] == "UC1.4")
    assert row["manual"]["manual_reason"] == {str(p): "wrong size" for p in packets}
    other = next(r for r in rows if r["requirement"] != "UC1.4")
    assert other["manual"]["manual_reason"] == {}


def test_compare_shows_the_agents_reason_and_your_pass_counts(make):
    from janett_ai.core.score import Finding

    client = make()
    capture_id, packets = _planted_flag(client)
    clean = next(i for i in range(50) if i not in packets)
    body = {"seconds": 1, "verdicts": [_verdict(packets, reason="wrong size"), _verdict([clean], verdict="pass")]}
    client.post(f"/captures/{capture_id}/manual-reviews", json=body)
    run_id = client.store.add_agent_run(capture_id, "UC1.4", "header-identification", 1, "fake:m", False)
    base = {"rule_id": "R", "rule_version": 1, "outcome": "fail", "citations": [], "fields": [], "round": 1}
    for explanation in ("An early invented explanation.", "The latest invented explanation."):
        obs = {**base, "packet": packets[0], "assessment": "agree", "explanation": explanation}
        client.store.add_agent_step(run_id, "observation", obs, role="observer", round=1)
    finding = Finding(requirement="UC1.4", packets=packets, note="An invented finding note.")
    client.store.finish_agent_run(run_id, "done", [finding], "", None, 1)
    row = next(r for r in client.get(f"/captures/{capture_id}/compare").json()["rows"] if r["requirement"] == "UC1.4")
    assert row["ai"]["agent_reason"] == {
        str(p): "The latest invented explanation." if p == packets[0] else "An invented finding note." for p in packets
    }
    assert (row["manual"]["passed_clean"], row["manual"]["passed_faulty"]) == (1, 0)
    assert "passed_clean" not in row["ai"]


def test_manual_review_without_ground_truth(make):
    client = make()
    pcap = client.get(f"/captures/{_generate(client)['id']}/pcap").content
    uploaded = client.post("/captures", files={"file": ("a.pcap", pcap)}).json()
    flag = {"requirement": "UC1.4", "packets": [0]}
    r = client.post(f"/captures/{uploaded['id']}/manual-reviews", json={"seconds": 5, "flags": [flag]})
    assert r.status_code == 200
    assert r.json()["score"] is None


def test_manual_review_missing_capture(make):
    flag = {"requirement": "UC1.4", "packets": [0]}
    r = make().post("/captures/999/manual-reviews", json={"seconds": 1, "flags": [flag]})
    assert r.status_code == 404


def _skill_text(client, **over):
    from janett_ai.core.skills import render_skill

    skill = client.store.skill("header-identification", 1)["skill"]
    return render_skill(skill.model_copy(update=over))


def test_list_and_read_skills(make):
    client = make()
    rows = client.get("/skills").json()
    assert [(r["name"], r["version"], r["status"]) for r in rows] == [
        ("concise-writing", 1, "approved"),
        ("header-identification", 1, "approved"),
        ("ipv6-header-check", 1, "approved"),
        ("unique-identification", 1, "approved"),
    ]
    one = client.get("/skills/header-identification/1").json()
    assert one["text"].startswith("---") and one["skill"]["covers"][0] == "UC1.1"
    assert client.get("/skills/header-identification/9").status_code == 404


def test_edit_skill_creates_draft_version(make):
    client = make()
    r = client.post("/skills/header-identification", json={"text": _skill_text(client, description="Edited.")})
    assert r.status_code == 200, r.text
    assert (r.json()["version"], r.json()["status"]) == (2, "draft")
    assert client.get("/skills/header-identification/2").json()["skill"]["description"] == "Edited."


def test_edit_skill_name_mismatch_is_422(make):
    client = make()
    r = client.post("/skills/other-name", json={"text": _skill_text(client)})
    assert r.status_code == 422
    assert client.post("/skills/header-identification", json={"text": "no frontmatter"}).status_code == 422


def test_approve_skill_twice_is_409(make):
    client = make()
    client.post("/skills/header-identification", json={"text": _skill_text(client, description="Edited.")})
    assert client.post("/skills/header-identification/2/approve").status_code == 409  # skips review
    assert client.post("/skills/header-identification/2/review").json()["status"] == "reviewed"
    assert client.post("/skills/header-identification/2/approve").json()["status"] == "approved"
    assert client.post("/skills/header-identification/2/approve").status_code == 409
    assert client.post("/skills/header-identification/2/retire").json()["status"] == "retired"
    assert client.post("/skills/nope/1/review").status_code == 404


class BlockingChat:
    """Blocks every `chat` call until the test sets `release`, then returns `turn`."""

    name = "fake:blocking"

    def __init__(self, turn):
        self.turn = turn
        self.release = threading.Event()

    def chat(self, system, messages, tools, think):
        self.release.wait(5)
        return self.turn


def _start_agent(client, capture_id, **over):
    body = {"capture_id": capture_id, "requirement_id": "UC1.4", "model": "fake:m", **over}
    return client.post("/agent-runs", json=body)


def _wait_agent(client, run_id):
    deadline = time.monotonic() + 5
    while True:
        run = client.get(f"/agent-runs/{run_id}").json()
        if run["status"] != "running" or time.monotonic() > deadline:
            return run
        time.sleep(0.02)


def test_models_lists_choices(make):
    assert make().get("/models").json() == MODELS


def test_agent_run_done_and_scored(make):
    client = make(chat=FakeChatProvider([expect(), *happy_turns()]))
    index_invented_spec(client.store)
    capture_id = _generate(client, faults=["bad_length"])["id"]
    r = _start_agent(client, capture_id, observer_budget=0)
    assert r.status_code == 202, r.text
    run = _wait_agent(client, r.json()["id"])
    assert run["status"] == "done", run
    assert run["score"][0]["recall"] == 1.0
    # Monitoring's capture summary, then three model turns and their three tool calls.
    assert [s["role"] for s in run["steps"] if s["kind"] in ("model", "tool")] == ["controller"] * 7
    assert [(p["id"], p["status"]) for p in run["proposed"]] == [("AI-uc14-len", "draft")]
    assert run["seconds"] >= 0
    assert (run["skill_name"], run["skill_version"], run["model"]) == ("header-identification", 1, "fake:m")
    # A non-Ollama run observes with its own model, and every role reads the built-in style skill (D84, D85).
    assert (run["observer_model"], run["style_name"], run["style_version"]) == ("fake:m", "concise-writing", 1)
    assert [x["id"] for x in client.get(f"/captures/{capture_id}/agent-runs").json()] == [run["id"]]
    (listed,) = client.get("/agent-runs").json()
    assert listed["id"] == run["id"] and listed["status"] == "done" and "steps" not in listed


def test_agent_runs_list_newest_first_with_a_limit(make):
    client = make()
    capture_id = _generate(client, faults=["bad_length"])["id"]
    ids = []
    for _ in range(3):
        ids.append(client.store.add_agent_run(capture_id, "UC1.4", "header-identification", 1, "fake:m", False))
        client.store.finish_agent_run(ids[-1], "done", [], "", None, 1.0)  # one run runs at a time
    assert [r["id"] for r in client.get("/agent-runs").json()] == ids[::-1]
    assert [r["id"] for r in client.get("/agent-runs?limit=2").json()] == ids[:0:-1]
    assert client.get("/agent-runs?limit=0").status_code == 422


def test_agent_run_scores_only_its_requirement(make):
    client = make(chat=FakeChatProvider([expect(), *happy_turns()]))
    index_invented_spec(client.store)
    capture_id = _generate(client, faults=["bad_length", "exercise_zero"])["id"]
    run = _wait_agent(client, _start_agent(client, capture_id).json()["id"])
    assert run["status"] == "done", run
    assert [s["requirement"] for s in run["score"]] == ["UC1.4"]
    assert run["score"][0]["recall"] == 1.0


def test_agent_run_provider_failure(make):
    client = make(chat=FakeChatProvider([expect(), ProviderError(message="connection refused")]))
    capture_id = _generate(client, faults=["bad_length"])["id"]
    run = _wait_agent(client, _start_agent(client, capture_id).json()["id"])
    assert run["status"] == "failed"
    assert "connection refused" in run["error"]


def test_agent_run_unexpected_exception_fails(make):
    client = make(chat=FakeChatProvider([expect(), RuntimeError("boom")]))
    capture_id = _generate(client)["id"]
    run = _wait_agent(client, _start_agent(client, capture_id).json()["id"])
    assert (run["status"], run["error"]) == ("failed", "boom")


def test_agent_run_no_skill_is_422(make):
    client = make()
    r = _start_agent(client, _generate(client)["id"], requirement_id="UC2.3")
    assert r.status_code == 422
    assert r.json()["detail"] == "No approved skill covers UC2.3."


def test_agent_run_unknown_model_is_422(make):
    client = make()
    assert _start_agent(client, _generate(client)["id"], model="nope:x").status_code == 422


def test_agent_run_missing_capture_or_requirement_is_404(make):
    client = make()
    assert _start_agent(client, 999).status_code == 404
    assert _start_agent(client, _generate(client)["id"], requirement_id="UC9.9").status_code == 404
    assert client.get("/agent-runs/999").status_code == 404
    assert client.get("/captures/999/agent-runs").status_code == 404


def test_second_run_is_409(make):
    chat = BlockingChat(finish())
    client = make(chat=chat)
    capture_id = _generate(client)["id"]
    try:
        run_id = _start_agent(client, capture_id).json()["id"]
        assert _start_agent(client, capture_id).status_code == 409
        running = client.get(f"/agent-runs/{run_id}").json()
        assert (running["status"], running["score"]) == ("running", None)
    finally:
        chat.release.set()
    assert _wait_agent(client, run_id)["status"] == "done"
    assert client.post(f"/agent-runs/{run_id}/stop").status_code == 409


def test_stop_agent_run(make):
    chat = BlockingChat(call("capture_summary", {}))
    client = make(chat=chat)
    capture_id = _generate(client)["id"]
    try:
        run_id = _start_agent(client, capture_id).json()["id"]
        r = client.post(f"/agent-runs/{run_id}/stop")
        assert (r.status_code, r.json()) == (200, {"stopping": True})
    finally:
        chat.release.set()
    run = _wait_agent(client, run_id)
    assert (run["status"], run["error"]) == ("stopped", "stopped by the user")


def test_finish_failure_still_ends_the_run(make, monkeypatch):
    client = make(chat=FakeChatProvider([expect(), finish(), expect(), finish()]))
    capture_id = _generate(client)["id"]
    real = client.store.finish_agent_run
    calls = []

    def flaky(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            raise RuntimeError("database is locked")
        return real(*args, **kwargs)

    monkeypatch.setattr(client.store, "finish_agent_run", flaky)
    first = _wait_agent(client, _start_agent(client, capture_id).json()["id"])
    assert first["status"] == "failed"
    assert "database is locked" in first["error"]
    second = _start_agent(client, capture_id)
    assert second.status_code == 202, second.text
    assert _wait_agent(client, second.json()["id"])["status"] == "done"


def test_thread_start_failure_is_500_and_frees_the_slot(make, monkeypatch):
    client = make(chat=FakeChatProvider([expect(), finish()]))
    capture_id = _generate(client)["id"]
    real_start = threading.Thread.start

    def start(self):
        if self.name.startswith("agent-run-"):
            raise RuntimeError("can't start new thread")
        return real_start(self)

    monkeypatch.setattr(threading.Thread, "start", start)
    r = _start_agent(client, capture_id)
    assert r.status_code == 500
    assert "can't start new thread" in r.json()["detail"]
    assert client.store.running_agent_run() is None
    (run,) = client.get(f"/captures/{capture_id}/agent-runs").json()
    assert run["status"] == "failed"
    assert client.post(f"/agent-runs/{run['id']}/stop").status_code == 409


def test_agent_run_poll_skips_the_pcap(make, monkeypatch):
    client = make(chat=FakeChatProvider([expect(), *happy_turns()]))
    index_invented_spec(client.store)
    capture_id = _generate(client, faults=["bad_length"])["id"]
    run_id = _start_agent(client, capture_id).json()["id"]
    monkeypatch.setattr(client.store, "capture", lambda _id: pytest.fail("read_agent_run loaded the pcap"))
    assert _wait_agent(client, run_id)["score"][0]["recall"] == 1.0


def test_restart_fails_a_running_agent_run(make_store):
    before = make_store()
    capture_id = before.add_capture("c", b"x", None)
    run_id = before.add_agent_run(capture_id, "UC1.4", "header-identification", 1, "fake:m", False)
    before.close()
    store = make_store(search_path=before.search_path)  # the restarted process opens the same database
    client = TestClient(create_app(store, FakeProvider([]), "secret", set(), models=lambda: MODELS), headers=KEY)
    run = client.get(f"/agent-runs/{run_id}").json()
    assert (run["status"], run["error"]) == ("failed", "interrupted by a restart")
    assert store.running_agent_run() is None


def test_compare_three_sides(make):
    client = make(chat=FakeChatProvider([expect(), *happy_turns()]))
    index_invented_spec(client.store)
    capture_id, packets = _planted_flag(client)
    flag = {"requirement": "UC1.4", "packets": packets}
    review = client.post(f"/captures/{capture_id}/manual-reviews", json={"seconds": 140, "flags": [flag]}).json()
    agent = _wait_agent(client, _start_agent(client, capture_id).json()["id"])
    assert agent["status"] == "done", agent
    run = _run(client, capture_id)
    data = client.get(f"/captures/{capture_id}/compare").json()
    assert data["has_ground_truth"] is True
    row = next(r for r in data["rows"] if r["requirement"] == "UC1.4")
    assert row["manual"]["recall"] == 1.0 and row["manual"]["seconds"] == 140
    assert row["manual"]["review_id"] == review["id"]
    assert row["ai"]["recall"] == 1.0 and row["ai"]["model"] == "fake:m" and row["ai"]["run_id"] == agent["id"]
    assert row["rules"]["recall"] == 1.0 and row["rules"]["run_id"] == run["id"]
    other = next(r for r in data["rows"] if r["requirement"] != "UC1.4")
    assert other["ai"] is None
    assert other["manual"]["planted"] == 0 and other["manual"]["recall"] is None
    reqs = {r["id"] for r in client.get("/requirements?protocol=dis").json() if r["drafting"] == "now"}
    assert {r["requirement"] for r in data["rows"]} == reqs


def test_compare_with_no_sides_run(make):
    client = make()
    data = client.get(f"/captures/{_generate(client)['id']}/compare").json()
    assert all(r["manual"] is None and r["ai"] is None and r["rules"] is None for r in data["rows"])


def test_compare_no_ground_truth(make):
    client = make()
    pcap = client.get(f"/captures/{_generate(client)['id']}/pcap").content
    uploaded = client.post("/captures", files={"file": ("a.pcap", pcap)}).json()
    flag = {"requirement": "UC1.4", "packets": [0]}
    client.post(f"/captures/{uploaded['id']}/manual-reviews", json={"seconds": 5, "flags": [flag]})
    _run(client, uploaded["id"])
    data = client.get(f"/captures/{uploaded['id']}/compare").json()
    assert data["has_ground_truth"] is False
    row = data["rows"][0]
    for side in ("manual", "rules"):
        assert row[side]["recall"] is None and row[side]["planted"] is None
    assert row["manual"]["seconds"] == 5 and row["manual"]["review_id"] is not None
    assert row["rules"]["run_id"] is not None


def test_compare_missing_capture_is_404(make):
    assert make().get("/captures/999/compare").status_code == 404


def test_compare_uses_the_newest_review_and_run(make):
    client = make()
    capture_id, packets = _planted_flag(client)
    flag = {"requirement": "UC1.4", "packets": packets}
    url = f"/captures/{capture_id}/manual-reviews"
    client.post(url, json={"seconds": 10, "flags": []})
    newest = client.post(url, json={"seconds": 20, "flags": [flag]}).json()
    _run(client, capture_id)
    last_run = _run(client, capture_id)
    row = next(r for r in client.get(f"/captures/{capture_id}/compare").json()["rows"] if r["requirement"] == "UC1.4")
    assert row["manual"]["review_id"] == newest["id"] and row["manual"]["seconds"] == 20
    assert row["rules"]["run_id"] == last_run["id"]


def test_hello_world_capture(make):
    client = make()
    r = client.post("/captures/hello-world/UC1.4")
    assert r.status_code == 200, r.text
    body = r.json()
    assert 10 <= body["datagrams"] <= 15
    assert [p["requirement"] for p in body["planted"]] == ["UC1.4"]
    names = [c["name"] for c in client.get("/captures").json()]
    assert "Hello world: UC1.4 PDU length accuracy" in names


def test_hello_world_errors(make):
    client = make()
    r = client.post("/captures/hello-world/UC2.3")
    assert r.status_code == 422
    assert "UC2.3 has no hello world yet." in r.text
    assert client.post("/captures/hello-world/UC9.9").status_code == 404


def test_requirements_include_fields(make):
    rows = {r["id"]: r for r in make().get("/requirements").json()}
    assert rows["UC1.4"]["hello_world"] == "bad_length"
    assert rows["UC1.4"]["fields"][:2] == ["index", "src"]
    assert rows["UC2.3"]["hello_world"] is None


# IPv6 captures, labels scoring, and protocol filters

from janett_ai.core.ipv6.generate import notebook_example
from janett_ai.core.requirements import load_requirements

IPV6_HELLO = [r.id for r in load_requirements("ipv6") if r.hello_world]


def _notebook(client, **fields):
    return client.post(
        "/captures", files={"file": ("notebook.csv", notebook_example())}, data={"protocol": "ipv6", **fields}
    )


def _approve(client, rule):
    stored = client.store.add_rule(rule)
    client.store.set_status(stored.id, stored.version, "reviewed")
    client.store.set_status(stored.id, stored.version, "approved")


def test_upload_notebook_csv_as_ipv6(make):
    client = make()
    r = _notebook(client)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["packets"], body["labeled"], body["protocol"]) == (10, True, "ipv6")
    (item,) = client.get("/captures").json()
    assert (item["protocol"], item["format"], item["packets"], item["labeled"]) == ("ipv6", "csv", 10, True)
    assert item["fault_kinds"] == []
    assert client.get(f"/captures/{body['id']}/pcap").content == notebook_example()


def test_upload_ipv6_pcap_without_the_csv_extension(make):
    client = make()
    pcap = client.get(f"/captures/{_generate(client, protocol='ipv6', faults=['version_not_6'])['id']}/pcap").content
    r = client.post("/captures", files={"file": ("trace.pcap", pcap)}, data={"protocol": "ipv6"})
    assert r.status_code == 200 and r.json()["packets"] == 12 and r.json()["labeled"] is False


def test_ipv4_pcap_uploaded_as_ipv6_is_422(make):
    client = make()
    pcap = client.get(f"/captures/{_generate(client)['id']}/pcap").content
    r = client.post("/captures", files={"file": ("dis.pcap", pcap)}, data={"protocol": "ipv6"})
    assert r.status_code == 422
    assert r.json()["detail"] == "This capture holds IPv4 packets, such as DIS, not IPv6. Choose DIS."


def test_empty_pcap_uploaded_as_ipv6_is_422(make):
    header = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
    r = make().post("/captures", files={"file": ("empty.pcap", header)}, data={"protocol": "ipv6"})
    assert r.status_code == 422 and r.json()["detail"] == "The upload has no IPv6 packets."


def test_csv_uploaded_as_dis_is_422(make):
    r = make().post("/captures", files={"file": ("notebook.csv", notebook_example())})
    assert r.status_code == 422 and "not a pcap" in r.text


def test_header_only_csv_is_422(make):
    header = notebook_example().splitlines()[0] + b"\n"
    r = make().post("/captures", files={"file": ("empty.csv", header)}, data={"protocol": "ipv6"})
    assert r.status_code == 422 and "no IPv6 packets" in r.text


def test_bad_csv_gives_the_csv_error(make):
    r = make().post("/captures", files={"file": ("bad.csv", b"a,b\n1,2\n")}, data={"protocol": "ipv6"})
    assert r.status_code == 422 and "'version'" in r.text


def test_unknown_protocol_is_422(make):
    assert make().post("/captures", files={"file": ("a.csv", b"x")}, data={"protocol": "tcp"}).status_code == 422


def test_generate_ipv6(make):
    client = make()
    cap = _generate(client, protocol="ipv6", packets=12, faults=["multicast_source"], seed=3)
    assert cap["planted"][0]["requirement"] == "IP6.3" and cap["packets"] == 12
    (item,) = client.get("/captures").json()
    assert (item["protocol"], item["fault_kinds"], item["has_planted"]) == ("ipv6", ["multicast_source"], True)


def test_generate_ipv6_rejects_a_pcap_fault(make):
    r = make().post("/captures/generate", json={"protocol": "ipv6", "faults": ["field_overflow"]})
    assert r.status_code == 422 and "field_overflow" in r.text


@pytest.mark.parametrize("requirement", IPV6_HELLO)
def test_ipv6_hello_world_scores_full_recall(make, requirement):
    client = make()
    r = client.post(f"/captures/hello-world/{requirement}")
    assert r.status_code == 200, r.text
    cap = r.json()
    assert cap["protocol"] == "ipv6" and cap["name"].startswith("Hello world") and cap["id"]
    run = _run(client, cap["id"])
    (row,) = [s for s in run["score"] if s["requirement"] == requirement]
    assert row["recall"] == 1.0 and row["false_alarms"] == 0
    assert {v["rule_id"] for v in run["verdicts"]} == {r.id for r in client.store.approved_rules("ipv6")}


def test_dis_hello_world_response_has_a_name_and_protocol(make):
    cap = make().post("/captures/hello-world/UC1.4").json()
    assert (cap["protocol"], cap["name"].startswith("Hello world")) == ("dis", True)


def test_hello_world_for_an_unknown_requirement_is_404(make):
    assert make().post("/captures/hello-world/IP6.99").status_code == 404


def test_notebook_example_hello_world(make):
    client = make()
    cap = client.post("/captures/hello-world/notebook-example").json()
    assert (cap["protocol"], cap["labeled"], cap["packets"], bool(cap["name"])) == ("ipv6", True, 10, True)


def test_labeled_capture_scores_one_row(make):
    client = make()
    capture_id = client.post("/captures/hello-world/notebook-example").json()["id"]
    run = _run(client, capture_id)
    (row,) = run["score"]
    assert (row["requirement"], row["planted"]) == ("IP6.*", 5)
    assert (row["detected"], row["false_alarms"]) == (5, 0)  # the approved rules find all five, and nothing else
    assert client.get(f"/runs/{run['id']}").json()["score"] == run["score"]
    flag = {"requirement": "IP6.1", "packets": [1, 2, 7]}  # 7 has no label
    review = client.post(f"/captures/{capture_id}/manual-reviews", json={"seconds": 9, "flags": [flag]}).json()
    (manual,) = review["score"]
    assert (manual["requirement"], manual["planted"], manual["detected"], manual["false_alarms"]) == ("IP6.*", 5, 2, 0)


def test_compare_on_the_notebook_example(make):
    client = make()
    capture_id = client.post("/captures/hello-world/notebook-example").json()["id"]
    flag = {"requirement": "IP6.2", "packets": [2, 6]}
    client.post(f"/captures/{capture_id}/manual-reviews", json={"seconds": 40, "flags": [flag]})
    run = _run(client, capture_id)
    data = client.get(f"/captures/{capture_id}/compare").json()
    assert data["has_ground_truth"] is True
    (row,) = data["rows"]
    assert row["requirement"] == "IP6.*" and row["title"] == "All IPv6 checks"
    assert (row["manual"]["planted"], row["manual"]["detected"], row["manual"]["seconds"]) == (5, 2, 40)
    assert row["rules"]["planted"] == 5 and row["rules"]["run_id"] == run["id"]
    assert row["ai"] is None


def test_compare_on_a_planted_ipv6_capture_lists_ipv6_requirements(make):
    client = make()
    capture_id = _generate(client, protocol="ipv6", faults=["version_not_6"])["id"]
    rows = client.get(f"/captures/{capture_id}/compare").json()["rows"]
    assert {r["requirement"] for r in rows} == {r.id for r in load_requirements("ipv6") if r.drafting == "now"}


def test_manual_review_on_ipv6_checks_requirement_and_packet(make):
    client = make()
    capture_id = client.post("/captures/hello-world/notebook-example").json()["id"]
    url = f"/captures/{capture_id}/manual-reviews"
    dis = client.post(url, json={"seconds": 1, "flags": [{"requirement": "UC1.4", "packets": [1]}]})
    assert dis.status_code == 422
    far = client.post(url, json={"seconds": 1, "flags": [{"requirement": "IP6.1", "packets": [99]}]})
    assert far.status_code == 422 and "IPv6 packet" in far.text


def test_ipv6_run_uses_only_ipv6_rules_even_after_a_dis_rule_is_approved(make):
    client = make()
    _approve(client, client.store.approved_rules("dis")[0].model_copy(update={"id": "DIS-EXTRA"}))
    ipv6_id = client.post("/captures/hello-world/IP6.1").json()["id"]
    dis_id = client.post("/captures/hello-world/UC1.4").json()["id"]
    ipv6_rules = {r.id for r in client.store.approved_rules("ipv6")}
    assert {v["rule_id"] for v in _run(client, ipv6_id)["verdicts"]} == ipv6_rules
    dis_ids = {v["rule_id"] for v in _run(client, dis_id)["verdicts"]}
    assert "DIS-EXTRA" in dis_ids and not dis_ids & ipv6_rules


def test_verdicts_report_not_evaluated(make):
    client = make()
    capture_id = client.post("/captures/hello-world/notebook-example").json()["id"]
    verdicts = {v["rule_id"]: v for v in _run(client, capture_id)["verdicts"]}
    assert verdicts["SEED6-HOP-LIMIT"]["not_evaluated"] == 1  # row 4 has no hop limit
    stored = {v["rule_id"]: v for v in client.get(f"/runs/{_run(client, capture_id)['id']}").json()["verdicts"]}
    assert stored["SEED6-HOP-LIMIT"]["not_evaluated"] == 1  # the count survives the store round trip


def test_requirements_filter_by_protocol(make):
    client = make()
    everything = client.get("/requirements").json()
    assert {r["protocol"] for r in everything} == {"dis", "ipv6"}
    assert {r["id"] for r in client.get("/requirements?protocol=ipv6").json()} == {
        r["id"] for r in everything if r["protocol"] == "ipv6"
    }
    assert all(r["protocol"] == "dis" for r in client.get("/requirements?protocol=dis").json())
    assert client.get("/requirements?protocol=tcp").status_code == 422


def test_ipv6_requirements_list_their_approved_rules(make):
    by_id = {r["id"]: r for r in make().get("/requirements?protocol=ipv6").json()}
    assert by_id["IP6.4"]["approved_rules"] == ["SEED6-PAYLOAD-LENGTH"]


def test_rules_filter_by_protocol(make):
    client = make()
    assert {r["protocol"] for r in client.get("/rules?protocol=ipv6").json()} == {"ipv6"}
    assert {r["protocol"] for r in client.get("/rules?protocol=dis&status=approved").json()} == {"dis"}
    assert {r["protocol"] for r in client.get("/rules").json()} == {"dis", "ipv6"}


def test_packets_use_the_capture_protocol_columns(make):
    client = make()
    capture_id = client.post("/captures/hello-world/notebook-example").json()["id"]
    body = client.get(f"/captures/{capture_id}/packets").json()
    assert body["protocol"] == "ipv6" and body["columns"] == list(fields_for("ipv6"))
    assert len(body["rows"]) == 10 and set(body["rows"][0]) == set(fields_for("ipv6"))
    dis = client.get(f"/captures/{_generate(client)['id']}/packets").json()
    assert dis["protocol"] == "dis" and dis["columns"] == list(fields_for("dis"))


def test_agent_run_needs_a_requirement_of_the_capture_protocol(make):
    client = make()
    capture_id = client.post("/captures/hello-world/IP6.1").json()["id"]
    r = _start_agent(client, capture_id, requirement_id="UC1.4")
    assert r.status_code == 422 and "IPv6" in r.text
    uc = _generate(client)["id"]
    assert _start_agent(client, uc, requirement_id="IP6.1").status_code == 422


def test_pcap_padding_does_not_fail_ip6_4_end_to_end(make):
    from janett_ai.core.ipv6.packets import Ipv6Packet, write_ipv6_pcap

    client = make()
    pcap = write_ipv6_pcap(
        [
            Ipv6Packet(
                ts_ns=1,
                src="2001:db8::1",
                dst="2001:db8::2",
                next_header=59,
                payload=b"ab" + b"\0" * 4,
                payload_length=2,
            )
        ]
    )
    capture_id = client.post("/captures", files={"file": ("p.pcap", pcap)}, data={"protocol": "ipv6"}).json()["id"]
    verdicts = {v["rule_id"]: v for v in _run(client, capture_id)["verdicts"]}
    assert verdicts["SEED6-PAYLOAD-LENGTH"]["outcome"] == "pass"


def test_labeled_compare_counts_only_the_newest_run_per_requirement(make):
    client = make()
    capture_id = client.post("/captures/hello-world/notebook-example").json()["id"]

    def finished(requirement, packets, seconds):
        run_id = client.store.add_agent_run(capture_id, requirement, "s", 1, "fake:m", False)
        findings = [Finding(requirement=requirement, packets=packets)]
        client.store.finish_agent_run(run_id, "done", findings, "", None, seconds)
        return run_id

    finished("IP6.1", [1, 2, 3], 100)  # an older rerun whose findings must not count
    finished("IP6.1", [1], 10)
    newest = finished("IP6.3", [6], 5)
    (row,) = client.get(f"/captures/{capture_id}/compare").json()["rows"]
    assert (row["ai"]["detected"], row["ai"]["false_alarms"], row["ai"]["seconds"]) == (2, 0, 15)
    assert row["ai"]["run_id"] == newest


def test_dis_upload_of_an_ipv6_pcap_is_422(make):
    client = make()
    pcap = client.get(f"/captures/{_generate(client, protocol='ipv6')['id']}/pcap").content
    r = client.post("/captures", files={"file": ("v6.pcap", pcap)})
    assert r.status_code == 422 and "Choose IPv6" in r.text
    assert client.get("/captures").json() and len(client.get("/captures").json()) == 1  # nothing was stored


def test_dis_upload_with_udp_on_other_ports_keeps_its_200(store):
    app = create_app(store, FakeProvider([]), "secret", set(), dis_ports=frozenset({4000}))
    client = TestClient(app, headers=KEY)
    pcap = _mixed_pcap(client)
    r = client.post("/captures", files={"file": ("mixed.pcap", pcap)})
    assert r.status_code == 200
    assert (r.json()["datagrams"], r.json()["non_dis"]) == (0, 42)


def test_ipv6_agent_run_evaluates_trials_as_ipv6(make):
    from janett_ai.testing import ScriptedChat

    client = make(chat=ScriptedChat(delay_s=0))
    index_rfcs(client.store)
    cap = client.post("/captures/hello-world/IP6.2").json()
    r = _start_agent(client, cap["id"], requirement_id="IP6.2")
    assert r.status_code == 202, r.text
    run = _wait_agent(client, r.json()["id"])
    assert run["status"] == "done", run
    (row,) = [s for s in run["score"] if s["requirement"] == "IP6.2"]
    assert row["recall"] == 1.0
    (rule,) = [x for x in client.store.rules() if x.author == "llm"]
    assert rule.protocol == "ipv6"


def test_packet_returns_its_sections(make):
    client = make()
    capture_id = client.post("/captures/hello-world/UC1.4").json()["id"]
    r = client.get(f"/captures/{capture_id}/packets/0")
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["index"], body["protocol"]) == (0, "dis")
    assert [s["key"] for s in body["sections"]] == ["capture", "header", "body"]


def test_packet_of_a_csv_capture_has_no_bytes(make):
    client = make()
    capture_id = client.post("/captures/hello-world/notebook-example").json()["id"]
    body = client.get(f"/captures/{capture_id}/packets/3").json()
    assert body["protocol"] == "ipv6" and all(s["hex"] is None for s in body["sections"])


def test_packet_404s_for_an_unknown_capture_or_index(make):
    client = make()
    capture_id = _generate(client)["id"]
    assert client.get(f"/captures/{capture_id}/packets/999").status_code == 404
    assert client.get(f"/captures/{capture_id}/packets/-1").status_code == 404
    assert client.get("/captures/12345/packets/0").status_code == 404


def test_health_lists_corpora(make):
    corpora = make().get("/health").json()["corpora"]
    assert {"dis", "ipv6"} <= set(corpora)


def test_refresh_wakes_the_worker_and_health_reports_ready(make_store):
    from janett_ai.core.embeddings import HashEmbedder

    store = make_store()
    app = create_app(store, FakeProvider([]), "secret", set(), embedder=HashEmbedder())
    with TestClient(app, headers=KEY) as client:
        assert client.post("/embeddings/refresh").status_code == 202
        deadline = time.monotonic() + 10
        while client.get("/health").json()["corpora"]["ipv6"] != "ready" and time.monotonic() < deadline:
            time.sleep(0.05)
        assert client.get("/health").json()["corpora"]["ipv6"] == "ready"
    assert store.vector_count("ipv6", "hash") == store.chunk_count("ipv6") > 0


def _import_standard(client, n=7):
    from janett_ai.core.standard import StandardRequirement

    client.store.upsert_standard_requirements(
        [
            StandardRequirement(
                requirement_id=f"S-{i}",
                revision=1,
                text=f"Invented amber gauge sentence {i}.",
                level="may" if i % 2 else "shall",
                status="approved",
            )
            for i in range(n)
        ]
    )


def test_standard_requirements_endpoint_paginates(make):
    client = make()
    _import_standard(client)
    page = client.get("/standard-requirements?limit=3&offset=2").json()
    assert page["total"] == 7 and page["ranked"] is False
    assert [r["requirement_id"] for r in page["rows"]] == ["S-2", "S-3", "S-4"]
    assert client.get("/standard-requirements?level=may").json()["total"] == 3
    found = client.get("/standard-requirements?q=sentence 4&limit=2").json()
    assert found["rows"][0]["requirement_id"] == "S-4"
    assert client.get("/standard-requirements?limit=0").status_code == 422
    assert client.get("/standard-requirements?level=must").status_code == 422


def test_related_and_passages_endpoints(make):
    client = make()
    _import_standard(client)
    assert client.get("/requirements/UC1.4/related").json() == []  # no vectors yet
    assert client.get("/requirements/NOPE/related").status_code == 404
    assert client.get("/requirements/IP6.2/related").json() == []  # the standard requirements are DIS only
    index_rfcs(client.store)
    found = client.get("/passages?corpus=ipv6&q=hop limit&k=3").json()
    assert 0 < len(found) <= 3
    assert set(found[0]) == {"chunk_id", "page", "text"}
    assert client.get("/passages?corpus=other&q=x").status_code == 422


def test_standard_requirements_search_pages_past_the_first_candidates(make):
    from janett_ai.core.standard import StandardRequirement

    client = make()
    client.store.upsert_standard_requirements(
        [
            StandardRequirement(
                requirement_id=f"M-{i:02d}",
                revision=1,
                text=f"Invented marble sentence {i}.",
                level="shall",
                status="ok",
            )
            for i in range(60)
        ]
    )
    first = client.get("/standard-requirements?q=marble&limit=25&offset=0").json()
    second = client.get("/standard-requirements?q=marble&limit=25&offset=25").json()
    assert first["ranked"] is True and second["ranked"] is True
    assert len(first["rows"]) == 25 and len(second["rows"]) == 25
    ids = [r["requirement_id"] for r in first["rows"] + second["rows"]]
    assert len(set(ids)) == 50
    assert second["total"] >= 50
    past = client.get("/standard-requirements?q=marble&limit=25&offset=500").json()
    assert past["rows"] == []
