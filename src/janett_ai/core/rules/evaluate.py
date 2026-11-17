"""Evaluate approved rules over capture records."""

from janett_ai.core.records import Protocol
from janett_ai.core.rules.model import CrossFieldParams, FieldParams, Rule, UniquenessParams, Verdict

MAX_PACKETS = 1000


def evaluate(rules: list[Rule], records: list[dict], protocol: Protocol = "dis") -> list[Verdict]:
    """Checks every rule against `records` and returns one verdict per rule.

    A rule that raises `TypeError` or `ValueError` gets an `error` verdict with
    the message in `detail`, and the other rules still run.

    A record in a rule's scope that lacks a field the rule reads is counted in
    `not_evaluated`, never as a pass.

    Raises:
        ValueError: If any rule isn't approved, or its protocol isn't `protocol`.
    """
    other = [r.id for r in rules if r.protocol != protocol]
    if other:
        raise ValueError(f"rules are not {protocol} rules: {', '.join(other)}")
    unapproved = [r.id for r in rules if r.status != "approved"]
    if unapproved:
        raise ValueError(f"rules are not approved: {', '.join(unapproved)}")
    return [_evaluate_or_error(rule, records) for rule in rules]


def _evaluate_or_error(rule: Rule, records: list[dict]) -> Verdict:
    try:
        return _evaluate_rule(rule, records)
    except (TypeError, ValueError) as exc:
        return Verdict(
            rule_id=rule.id,
            rule_version=rule.version,
            outcome="error",
            checked=0,
            failed=0,
            packets=[],
            detail=f"rule could not be evaluated: {type(exc).__name__}: {exc}",
        )


def referenced_fields(rule: Rule) -> list[str]:
    """Returns the record fields that `rule` reads."""
    p = rule.params
    if isinstance(p, FieldParams):
        return [p.field]
    if isinstance(p, CrossFieldParams):
        return [p.left, p.right]
    return [*p.key, p.distinct]


def _in_scope(rule: Rule, records: list[dict]) -> tuple[list[dict], list[dict]]:
    """Splits the records in `rule`'s scope into those with every field it reads and those missing one."""
    fields = referenced_fields(rule)
    complete: list[dict] = []
    missing: list[dict] = []
    for r in records:
        if rule.applies_to is not None and r.get("pdu_type") not in rule.applies_to:
            continue
        (missing if any(r.get(f) is None for f in fields) else complete).append(r)
    return complete, missing


def _missing_detail(rule: Rule, missing: list[dict]) -> str:
    fields = referenced_fields(rule)
    absent = sorted({f for r in missing for f in fields if r.get(f) is None}, key=fields.index)
    verb = "is" if len(absent) == 1 else "are"
    return f"{len(missing)} not evaluated: {', '.join(absent)} {verb} missing"


def _verdict(rule: Rule, checked: int, failed: int, packets: list[int], detail: str, missing: list[dict]) -> Verdict:
    skipped = len(missing)
    if checked == 0 and skipped:
        outcome, detail = "not_evaluated", _missing_detail(rule, missing)
    elif checked == 0:
        outcome, detail = "not_applicable", "no records in scope"
    else:
        if failed:
            outcome = "fail"
        else:
            outcome, detail = "pass", f"{checked} checked, none failed"
        if skipped:
            detail += f"; {_missing_detail(rule, missing)}"
    return Verdict(
        rule_id=rule.id,
        rule_version=rule.version,
        outcome=outcome,
        checked=checked,
        failed=failed,
        not_evaluated=skipped,
        packets=packets[:MAX_PACKETS],
        detail=detail,
    )


def _evaluate_rule(rule: Rule, records: list[dict]) -> Verdict:
    scoped, missing = _in_scope(rule, records)
    if isinstance(rule.params, UniquenessParams):
        return _evaluate_uniqueness(rule, rule.params, scoped, missing)
    packets: list[int] = []
    detail = ""
    for rec in scoped:
        if isinstance(rule.params, FieldParams):
            ok, why = _check_field_rule(rule.params, rec)
        else:
            ok, why = _check_cross_field(rule.params, rec)
        if not ok:
            if not packets:
                detail = f"{why} (packet {rec['index']})"
            packets.append(rec["index"])
    return _verdict(rule, len(scoped), len(packets), packets, detail, missing)


def _check_field_rule(p: FieldParams, rec: dict) -> tuple[bool, str]:
    actual, v = rec[p.field], p.value
    match p.op:
        case "eq":
            return actual == v, f"{p.field} is {actual}; expected {v}"
        case "ne":
            return actual != v, f"{p.field} is {actual}; expected anything but {v}"
        case "in":
            return actual in v, f"{p.field} is {actual}; expected one of {v}"
        case _:
            return v[0] <= actual <= v[1], f"{p.field} is {actual}; expected {v[0]} to {v[1]}"


def _check_cross_field(p: CrossFieldParams, rec: dict) -> tuple[bool, str]:
    left, right = rec[p.left], rec[p.right]
    return left == right, f"{p.left} is {left}; expected {p.right} ({right})"


def _evaluate_uniqueness(rule: Rule, p: UniquenessParams, scoped: list[dict], missing: list[dict]) -> Verdict:
    groups: dict[tuple, list[dict]] = {}
    for rec in scoped:
        groups.setdefault(tuple(rec[k] for k in p.key), []).append(rec)
    packets: list[int] = []
    failed_groups = 0
    detail = ""
    for key, members in groups.items():
        distinct = {m[p.distinct] for m in members}
        if len(distinct) <= p.max_distinct:
            continue
        failed_groups += 1
        first = members[0][p.distinct]
        bad = [m for m in members if m[p.distinct] != first]
        if not detail:
            label = ", ".join(f"{k}={v}" for k, v in zip(p.key, key, strict=True))
            detail = f"{p.distinct} is {bad[0][p.distinct]}; expected {first} for {label} (packet {bad[0]['index']})"
        packets.extend(m["index"] for m in bad)
    return _verdict(rule, len(groups), failed_groups, packets, detail, missing)
