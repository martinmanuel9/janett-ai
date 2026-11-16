"""Score rule verdicts against the faults that the generator planted."""

from pydantic import BaseModel

from janett_ai.core.generate import PlantedFault
from janett_ai.core.rules.model import Rule, Verdict


class RequirementScore(BaseModel):
    """How well the rules that cite a requirement found its planted packets."""

    requirement: str
    planted: int
    detected: int
    false_alarms: int


def score(verdicts: list[Verdict], rules: list[Rule], planted: list[PlantedFault]) -> list[RequirementScore]:
    """Compares failing packets, per cited requirement, with planted packets.

    Returns a row for each requirement with planted faults and for each requirement
    with false alarms, sorted by requirement ID.
    """
    cites = {r.id: r.cites for r in rules}
    failing: dict[str, set[int]] = {}
    for v in verdicts:
        if v.outcome == "error":
            continue  # an error verdict checked nothing, so it detects nothing
        for requirement in cites.get(v.rule_id, []):
            failing.setdefault(requirement, set()).update(v.packets)
    expected: dict[str, set[int]] = {}
    for p in planted:
        expected.setdefault(p.requirement, set()).update(p.packets)

    rows = []
    for requirement in sorted(expected.keys() | failing.keys()):
        want, got = expected.get(requirement, set()), failing.get(requirement, set())
        if not want and not got:
            continue
        rows.append(
            RequirementScore(
                requirement=requirement,
                planted=len(want),
                detected=len(want & got),
                false_alarms=len(got - want),
            )
        )
    return rows
