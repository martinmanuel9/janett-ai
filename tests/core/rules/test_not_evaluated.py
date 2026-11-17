from janett_ai.core.rules.model import Verdict


def test_verdict_accepts_not_evaluated_outcome():
    v = Verdict(rule_id="R", rule_version=1, outcome="not_evaluated", checked=0, failed=0, packets=[], detail="")
    assert v.not_evaluated == 0
    assert v.model_dump()["not_evaluated"] == 0
