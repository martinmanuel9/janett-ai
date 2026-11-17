import json

import pytest

from janett_ai.core.drafting import Critique, DraftError, critique, draft_rules, explain
from janett_ai.core.provider import FakeProvider
from janett_ai.core.requirements import load_requirements
from janett_ai.core.rules.model import Rule, Verdict
from janett_ai.core.spec import SpecExcerpt

REQS = {r.id: r for r in load_requirements()}


def _rule(rule_id="AI-UC1.5-tei", cites=None, **over):
    base = {
        "id": rule_id,
        "title": "TEI is 0 or 1",
        "cites": ["UC1.5"] if cites is None else cites,
        "applies_to": [1],
        "kind": "field",
        "params": {"field": "status_tei", "op": "in", "value": [0, 1]},
    }
    return {**base, **over}


def _bad():
    return _rule(params={"field": "no_such_field", "op": "eq", "value": 1})


def test_draft_valid():
    provider = FakeProvider([{"rules": [_rule()]}])
    rules = draft_rules(provider, REQS["UC1.5"], [])
    assert len(rules) == 1
    rule = rules[0]
    assert isinstance(rule, Rule)
    assert (rule.status, rule.author, rule.version) == ("draft", "llm", 1)
    assert "UC1.5" in rule.cites


def test_draft_retry():
    provider = FakeProvider([{"rules": [_bad()]}, {"rules": [_rule()]}])
    rules = draft_rules(provider, REQS["UC1.5"], [])
    assert [r.id for r in rules] == ["AI-UC1.5-tei"]
    assert len(provider.calls) == 2
    assert "no_such_field" in provider.calls[1][1]
    assert "unknown field" in provider.calls[1][1]


def test_draft_fails_twice():
    provider = FakeProvider([{"rules": [_bad()]}, {"rules": [_bad()]}])
    with pytest.raises(DraftError) as exc:
        draft_rules(provider, REQS["UC1.5"], [])
    assert len(exc.value.raw) == 2
    assert json.loads(exc.value.raw[0])["rules"][0]["id"] == "AI-UC1.5-tei"
    assert exc.value.errors


def test_provider_error_counts_as_failed_attempt():
    provider = FakeProvider(["not json at all", {"rules": [_rule()]}])
    rules = draft_rules(provider, REQS["UC1.5"], [])
    assert len(rules) == 1
    assert len(provider.calls) == 2


def test_provider_errors_twice_keep_raw():
    provider = FakeProvider(["garbage one", "garbage two"])
    with pytest.raises(DraftError) as exc:
        draft_rules(provider, REQS["UC1.5"], [])
    assert exc.value.raw == ["garbage one", "garbage two"]


def test_draft_later_rejected_before_any_call():
    provider = FakeProvider([{"rules": [_rule()]}])
    with pytest.raises(ValueError, match="UC2.3"):
        draft_rules(provider, REQS["UC2.3"], [])
    assert provider.calls == []


def test_prompt_has_excerpts():
    provider = FakeProvider([{"rules": [_rule()]}])
    draft_rules(provider, REQS["UC1.5"], [SpecExcerpt(42, "PDU Status record layout")])
    system, user = provider.calls[0]
    assert "p. 42" in user
    assert "PDU Status record layout" in user
    assert REQS["UC1.5"].text in user
    assert "status_tei" in system + user
    for kind in ("field", "cross_field", "uniqueness"):
        assert kind in system


@pytest.mark.parametrize("cites", [["IEEE 1278.1 sec 5"], ["UC1.4", "UC1.5"], [], ["UC1.5", "UC1.5"]])
def test_cites_is_only_the_requirement(cites):
    provider = FakeProvider([{"rules": [_rule(cites=cites)]}])
    (rule,) = draft_rules(provider, REQS["UC1.5"], [])
    assert rule.cites == ["UC1.5"]


@pytest.mark.parametrize(
    ("drafted", "expected"),
    [
        ("UC1.5 tei/check", "AI-UC1.5-tei-check"),
        ("AI-ok_id.1", "AI-ok_id.1"),
        ("../../x?y#z", "AI-..-..-x-y-z"),
        ("τει", "AI----"),
    ],
)
def test_drafted_ids_use_safe_characters(drafted, expected):
    provider = FakeProvider([{"rules": [_rule(drafted)]}])
    (rule,) = draft_rules(provider, REQS["UC1.5"], [])
    assert rule.id == expected


def test_ids_are_prefixed_and_unique_in_batch():
    rules = [_rule("tei"), _rule("AI-tei"), _rule("tei")]
    provider = FakeProvider([{"rules": rules}])
    ids = [r.id for r in draft_rules(provider, REQS["UC1.5"], [])]
    assert ids == ["AI-tei", "AI-tei-2", "AI-tei-3"]


def test_critique_returns_verdict_and_remarks():
    provider = FakeProvider([{"verdict": "revise", "remarks": ["too broad"]}])
    rule = Rule.model_validate({**_rule(), "version": 1, "status": "draft", "author": "llm"})
    result = critique(provider, rule, REQS["UC1.5"], [SpecExcerpt(7, "text")])
    assert result == Critique(verdict="revise", remarks=["too broad"])
    assert "p. 7" in provider.calls[0][1]
    assert "AI-UC1.5-tei" in provider.calls[0][1]


def _verdict():
    return Verdict(
        rule_id="AI-UC1.5-tei",
        rule_version=1,
        outcome="fail",
        checked=100,
        failed=20,
        packets=list(range(20)),
        detail="20 of 100 failed",
    )


def test_explain_caps_records():
    provider = FakeProvider([{"explanation": "Packet 0 has status_tei 2."}])
    rule = Rule.model_validate({**_rule(), "version": 1, "status": "draft", "author": "llm"})
    records = [{"index": i, "status_tei": 2} for i in range(20)]
    text = explain(provider, _verdict(), rule, REQS["UC1.5"], records)
    assert text == "Packet 0 has status_tei 2."
    user = provider.calls[0][1]
    assert user.count('"index"') == 5
    assert '"index": 4' in user
    assert '"index": 5' not in user


def _refs(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref":
                yield value
            else:
                yield from _refs(value)
    elif isinstance(node, list):
        for item in node:
            yield from _refs(item)


def _resolves(doc, ref):
    assert ref.startswith("#/"), ref
    node = doc
    for part in ref[2:].split("/"):
        assert isinstance(node, dict) and part in node, f"dangling {ref}"
        node = node[part]


@pytest.mark.parametrize("name", ["_DRAFT_SCHEMA", "_CRITIQUE_SCHEMA", "_EXPLAIN_SCHEMA"])
def test_schema_refs_resolve_from_root(name):
    from janett_ai.core import drafting

    schema = getattr(drafting, name)
    for ref in _refs(schema):
        _resolves(schema, ref)


def test_draft_schema_constrains_params_with_refs():
    from janett_ai.core import drafting

    refs = set(_refs(drafting._DRAFT_SCHEMA))
    assert {"#/$defs/FieldParams", "#/$defs/CrossFieldParams", "#/$defs/UniquenessParams"} <= refs


def test_draft_ipv6_uses_ipv6_fields_and_labels_rfc_sections():
    hop = {
        "id": "AI-IP6.2-hop",
        "title": "Hop limit is 0 to 255",
        "cites": ["IP6.2"],
        "applies_to": None,
        "kind": "field",
        "protocol": "ipv6",
        "params": {"field": "hop_limit", "op": "range", "value": [0, 255]},
    }
    provider = FakeProvider([{"rules": [hop]}])
    (rule,) = draft_rules(provider, REQS["IP6.2"], [SpecExcerpt("8200 §3", "Hop Limit 8-bit")])
    assert rule.protocol == "ipv6"
    system, user = provider.calls[0][:2]
    assert "IPv6" in system and "hop_limit" in system and "pdu_type" not in system
    assert "[8200 §3]" in user


def _ipv6_item(req_id, params):
    # No "protocol" key: the requirement decides it, not the model.
    return {
        "id": f"AI-{req_id}-x",
        "title": "t",
        "cites": [req_id],
        "applies_to": None,
        "kind": "field",
        "params": params,
    }


def test_draft_ipv6_without_protocol_key_uses_requirement_protocol():
    provider = FakeProvider([{"rules": [_ipv6_item("IP6.1", {"field": "version", "op": "eq", "value": 6})]}])
    (rule,) = draft_rules(provider, REQS["IP6.1"], [])
    assert (rule.protocol, rule.cites) == ("ipv6", ["IP6.1"])


def test_draft_ipv6_shared_field_rule_is_never_stored_as_dis():
    provider = FakeProvider([{"rules": [_ipv6_item("IP6.3", {"field": "src", "op": "ne", "value": "::"})]}])
    (rule,) = draft_rules(provider, REQS["IP6.3"], [])
    assert (rule.protocol, rule.cites) == ("ipv6", ["IP6.3"])


def test_draft_overrides_a_wrong_protocol_from_the_model():
    item = {**_ipv6_item("IP6.3", {"field": "src", "op": "ne", "value": "::"}), "protocol": "dis"}
    (rule,) = draft_rules(FakeProvider([{"rules": [item]}]), REQS["IP6.3"], [])
    assert rule.protocol == "ipv6"


def test_finalize_rejects_a_draft_of_the_other_protocol():
    from janett_ai.core.drafting import finalize_drafts
    from janett_ai.core.rules.model import RuleDraft

    dis = RuleDraft.model_validate(_rule(cites=[]))
    with pytest.raises(ValueError, match="is for dis, but IP6.3 is ipv6"):
        finalize_drafts([dis], REQS["IP6.3"])
