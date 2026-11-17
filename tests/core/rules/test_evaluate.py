import pytest
from pydantic import ValidationError

from janett_ai.core.records import FIELDS
from janett_ai.core.requirements import load_requirements
from janett_ai.core.rules.evaluate import evaluate
from janett_ai.core.rules.model import Rule, load_seed_rules, rule_json_schema


def make_record(index: int, **over):
    rec = dict.fromkeys(FIELDS)
    rec.update(index=index, pdu_type=1)
    rec.update(over)
    return rec


def make_rule(kind, params, applies_to=None, status="approved") -> Rule:
    return Rule.model_validate(
        {
            "id": "T",
            "version": 1,
            "title": "t",
            "cites": ["UC1.1"],
            "applies_to": applies_to,
            "kind": kind,
            "params": params,
            "status": status,
            "author": "seed",
        }
    )


def seed(rule_id: str) -> Rule:
    return next(r for r in load_seed_rules() if r.id == rule_id)


def test_seed_rules_valid():
    rules = load_seed_rules()
    ids = {r.id for r in load_requirements()}
    assert len(rules) == 14
    assert all(r.status == "approved" for r in rules)
    assert all(c in ids for r in rules for c in r.cites)


def test_field_rule():
    recs = [make_record(i, protocol_version=v) for i, v in enumerate([7, 6, 7])]
    (v,) = evaluate([seed("SEED-VERSION")], recs)
    assert v.outcome == "fail"
    assert v.failed == 1
    assert v.checked == 3
    assert v.packets == [1]
    assert v.detail == "protocol_version is 6; expected 7 (packet 1)"


def test_cross_field_rule():
    recs = [
        make_record(0, length=144, datagram_length=144),
        make_record(1, length=144, datagram_length=140),
    ]
    (v,) = evaluate([seed("SEED-LENGTH")], recs)
    assert v.packets == [1]
    assert v.outcome == "fail"


def test_uniqueness_rule():
    recs = [
        make_record(0, entity_site=1, entity_app=1, src="10.0.0.1:3000"),
        make_record(1, entity_site=1, entity_app=1, src="10.0.0.2:3000"),
    ]
    (v,) = evaluate([seed("SEED-SITE-APP")], recs)
    assert v.outcome == "fail"
    assert v.packets == [1]
    assert v.checked == 1
    assert v.failed == 1


def test_uniqueness_pass_and_uses_index_field():
    recs = [
        make_record(5, entity_site=1, entity_app=1, src="a:1"),
        make_record(9, entity_site=1, entity_app=1, src="a:1"),
    ]
    (v,) = evaluate([seed("SEED-SITE-APP")], recs)
    assert v.outcome == "pass"
    recs[1]["src"] = "b:1"
    (v,) = evaluate([seed("SEED-SITE-APP")], recs)
    assert v.packets == [9]


def test_none_fields_out_of_scope():
    recs = [make_record(0, protocol_version=None), make_record(1, protocol_version=7)]
    (v,) = evaluate([seed("SEED-VERSION")], recs)
    assert v.checked == 1
    assert v.outcome == "pass"


def test_not_applicable():
    recs = [make_record(0, pdu_type=2, entity_site=1, entity_app=1, src="a:1")]
    (v,) = evaluate([seed("SEED-SITE-APP")], recs)
    assert v.outcome == "not_applicable"
    assert v.checked == 0


def test_range_and_in_ops():
    recs = [make_record(i, exercise_id=e) for i, e in enumerate([1, 5, 9])]
    r = make_rule("field", {"field": "exercise_id", "op": "range", "value": [1, 5]})
    assert evaluate([r], recs)[0].packets == [2]
    r = make_rule("field", {"field": "exercise_id", "op": "in", "value": [1, 9]})
    assert evaluate([r], recs)[0].packets == [1]


def test_rejects_unapproved():
    r = make_rule("field", {"field": "exercise_id", "op": "ne", "value": 0}, status="draft")
    with pytest.raises(ValueError):
        evaluate([r], [])


def test_unknown_field_rejected():
    with pytest.raises(ValidationError):
        make_rule("field", {"field": "bogus", "op": "eq", "value": 1})
    with pytest.raises(ValidationError):
        make_rule("cross_field", {"left": "length", "right": "bogus"})
    with pytest.raises(ValidationError):
        make_rule("uniqueness", {"key": ["bogus"], "distinct": "src"})
    with pytest.raises(ValidationError):
        make_rule("uniqueness", {"key": ["src"], "distinct": "bogus"})


def test_kind_params_mismatch_rejected():
    with pytest.raises(ValidationError):
        make_rule("field", {"left": "length", "right": "datagram_length"})
    with pytest.raises(ValidationError):
        make_rule("cross_field", {"field": "length", "op": "eq", "value": 1})


@pytest.mark.parametrize(
    "params",
    [
        {"field": "length", "op": "in", "value": 3},
        {"field": "length", "op": "range", "value": [1]},
        {"field": "length", "op": "range", "value": [5, 1]},
        {"field": "length", "op": "eq", "value": [1]},
    ],
)
def test_bad_op_values_rejected(params):
    with pytest.raises(ValidationError):
        make_rule("field", params)


def test_packets_capped():
    recs = [make_record(i, protocol_version=6) for i in range(1500)]
    (v,) = evaluate([seed("SEED-VERSION")], recs)
    assert v.failed == 1500
    assert len(v.packets) == 1000


def test_rule_json_schema_omits_server_fields():
    schema = rule_json_schema()
    props = schema["properties"]
    assert {"status", "author", "version"}.isdisjoint(props)
    assert {"id", "title", "cites", "applies_to", "kind", "params"} <= set(props)


@pytest.mark.parametrize("bad", [0, -1])
def test_max_distinct_below_one_rejected(bad):
    with pytest.raises(ValidationError):
        make_rule("uniqueness", {"key": ["src"], "distinct": "dst", "max_distinct": bad})


def test_fields_have_types():
    from janett_ai.core.records import FIELDS

    assert FIELDS["src"].type == "str" and FIELDS["dst"].type == "str"
    assert {f.type for name, f in FIELDS.items() if name not in ("src", "dst")} == {"int"}


@pytest.mark.parametrize(
    "params",
    [
        {"field": "src", "op": "range", "value": [0, 5]},
        {"field": "src", "op": "eq", "value": 7},
        {"field": "dst", "op": "in", "value": [1, 2]},
        {"field": "exercise_id", "op": "eq", "value": "1"},
        {"field": "exercise_id", "op": "eq", "value": True},
        {"field": "exercise_id", "op": "in", "value": [True, 2]},
        {"field": "exercise_id", "op": "in", "value": []},
        {"field": "exercise_id", "op": "range", "value": ["a", "b"]},
    ],
)
def test_field_params_type_checked(params):
    with pytest.raises(ValidationError):
        make_rule("field", params)


def test_str_field_takes_str_values():
    recs = [make_record(0, src="10.0.0.1:3000"), make_record(1, src="10.0.0.2:3000")]
    r = make_rule("field", {"field": "src", "op": "ne", "value": "10.0.0.2:3000"})
    assert evaluate([r], recs)[0].packets == [1]
    r = make_rule("field", {"field": "src", "op": "in", "value": ["10.0.0.1:3000"]})
    assert evaluate([r], recs)[0].packets == [1]


@pytest.mark.parametrize("applies_to", [[], [True], ["1"]])
def test_applies_to_strict_and_non_empty(applies_to):
    with pytest.raises(ValidationError):
        make_rule("field", {"field": "exercise_id", "op": "ne", "value": 0}, applies_to=applies_to)


def test_rule_that_raises_gives_error_verdict_and_run_continues():
    from janett_ai.core.rules.model import FieldParams

    good = make_rule("field", {"field": "exercise_id", "op": "ne", "value": 0})
    bad = good.model_copy(
        update={"id": "BAD", "params": FieldParams.model_construct(field="src", op="range", value=[0, 5])}
    )
    recs = [make_record(0, src="10.0.0.1:3000", exercise_id=1)]
    error, ok = evaluate([bad, good], recs)
    assert (error.rule_id, error.outcome, error.packets, error.failed) == ("BAD", "error", [], 0)
    assert "TypeError" in error.detail
    assert ok.outcome == "pass"


def test_retired_status_is_valid():
    r = make_rule("field", {"field": "exercise_id", "op": "ne", "value": 0}, status="retired")
    assert r.status == "retired"
    with pytest.raises(ValueError):
        evaluate([r], [])
