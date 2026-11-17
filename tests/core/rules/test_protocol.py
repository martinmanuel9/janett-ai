import pytest
from pydantic import ValidationError

from janett_ai.core.ipv6.fields import IPV6_FIELDS
from janett_ai.core.records import FIELDS, fields_for
from janett_ai.core.requirements import load_requirements
from janett_ai.core.rules.evaluate import evaluate
from janett_ai.core.rules.model import Rule, RuleDraft, load_seed_rules

HOP = {"field": "hop_limit", "op": "range", "value": [0, 255]}


def draft(protocol, applies_to=None, params=HOP):
    return RuleDraft.model_validate(
        {
            "id": "T",
            "title": "t",
            "cites": ["IP6.2"],
            "applies_to": applies_to,
            "kind": "field",
            "protocol": protocol,
            "params": params,
        }
    )


def test_ipv6_fields_in_order():
    assert list(IPV6_FIELDS)[:5] == ["index", "ts_ns", "src", "dst", "version"]
    assert len(IPV6_FIELDS) == 20
    assert fields_for("dis") is FIELDS
    assert fields_for("ipv6") is IPV6_FIELDS


def test_shared_field_types_match():
    for name in FIELDS.keys() & IPV6_FIELDS.keys():
        assert FIELDS[name].type == IPV6_FIELDS[name].type


def test_ipv6_rule_validates_against_ipv6_fields():
    assert draft("ipv6").protocol == "ipv6"
    with pytest.raises(ValidationError, match="unknown field 'hop_limit'"):
        draft("dis")


def test_ipv6_rule_rejects_applies_to():
    with pytest.raises(ValidationError, match="applies_to"):
        draft("ipv6", applies_to=[1])


def test_ipv6_rule_rechecks_types():
    with pytest.raises(ValidationError, match="must be int"):
        draft("ipv6", params={"field": "hop_limit", "op": "eq", "value": "x"})


def test_dis_rule_default_protocol():
    assert all(r.protocol == "dis" for r in load_seed_rules()[:7])
    assert all(r.protocol == "ipv6" for r in load_seed_rules()[7:])


def ipv6_rule(params=HOP, kind="field") -> Rule:
    return Rule.model_validate(
        {
            "id": "V",
            "version": 1,
            "title": "t",
            "cites": ["IP6.2"],
            "applies_to": None,
            "kind": kind,
            "protocol": "ipv6",
            "params": params,
            "status": "approved",
            "author": "seed",
        }
    )


def ipv6_record(index, **over):
    rec = dict.fromkeys(IPV6_FIELDS)
    rec.update(index=index, hop_limit=64)
    rec.update(over)
    return rec


def test_evaluate_rejects_other_protocol():
    dis_rule = load_seed_rules()[0]
    with pytest.raises(ValueError, match=dis_rule.id):
        evaluate([dis_rule], [], protocol="ipv6")
    with pytest.raises(ValueError, match="V"):
        evaluate([ipv6_rule()], [])


def test_missing_field_is_not_evaluated():
    records = [ipv6_record(0), ipv6_record(1, hop_limit=None), ipv6_record(2)]
    (v,) = evaluate([ipv6_rule()], records, protocol="ipv6")
    assert (v.checked, v.not_evaluated, v.outcome) == (2, 1, "pass")
    assert v.detail == "2 checked, none failed; 1 not evaluated: hop_limit is missing"


def test_a_failure_with_missing_fields_names_them_too():
    records = [ipv6_record(0, hop_limit=300), ipv6_record(1, hop_limit=None)]
    (v,) = evaluate([ipv6_rule()], records, protocol="ipv6")
    assert v.outcome == "fail" and v.not_evaluated == 1
    assert v.detail.endswith("; 1 not evaluated: hop_limit is missing")


def test_all_missing_is_not_evaluated_outcome():
    records = [ipv6_record(i, hop_limit=None) for i in range(3)]
    (v,) = evaluate([ipv6_rule()], records, protocol="ipv6")
    assert v.outcome == "not_evaluated"
    assert v.not_evaluated == 3
    assert v.detail == "3 not evaluated: hop_limit is missing"


def test_no_records_is_not_applicable():
    (v,) = evaluate([ipv6_rule()], [], protocol="ipv6")
    assert (v.outcome, v.not_evaluated) == ("not_applicable", 0)


def test_dis_not_applicable_unchanged():
    rule = next(r for r in load_seed_rules() if r.applies_to)
    rec = dict.fromkeys(FIELDS)
    rec.update(index=0, pdu_type=250)
    (v,) = evaluate([rule], [rec])
    assert (v.outcome, v.not_evaluated) == ("not_applicable", 0)


def test_uniqueness_missing_key_or_distinct_is_not_evaluated():
    rule = ipv6_rule({"key": ["src"], "distinct": "hop_limit"}, kind="uniqueness")
    records = [
        ipv6_record(0, src="a"),
        ipv6_record(1, src=None),
        ipv6_record(2, src="a", hop_limit=None),
    ]
    (v,) = evaluate([rule], records, protocol="ipv6")
    assert (v.checked, v.not_evaluated, v.outcome) == (1, 2, "pass")


def test_load_requirements_filters_by_protocol():
    assert len(load_requirements("dis")) == 8
    assert all(r.protocol == "dis" for r in load_requirements("dis"))
    assert len(load_requirements()) >= 8


def test_rule_rejects_cites_of_the_other_protocol():
    shared = {"field": "src", "op": "ne", "value": "::"}
    with pytest.raises(ValidationError, match="DIS rule T can't cite IP6.3; IP6.3 is a requirement for IPv6"):
        RuleDraft.model_validate(
            {"id": "T", "title": "t", "cites": ["IP6.3"], "applies_to": None, "kind": "field", "params": shared}
        )
    with pytest.raises(ValidationError, match="IPv6 rule T can't cite UC1.1; UC1.1 is a requirement for DIS"):
        RuleDraft.model_validate(
            {
                "id": "T",
                "title": "t",
                "cites": ["UC1.1"],
                "applies_to": None,
                "kind": "field",
                "protocol": "ipv6",
                "params": shared,
            }
        )


def test_for_protocol_overrides_the_authors_protocol():
    raw = {"id": "T", "title": "t", "cites": ["IP6.2"], "applies_to": None, "kind": "field", "params": HOP}
    assert RuleDraft.for_protocol(raw, "ipv6").protocol == "ipv6"
    assert RuleDraft.for_protocol({**raw, "protocol": "dis"}, "ipv6").protocol == "ipv6"
