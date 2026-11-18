"""Score rule verdicts against the faults that the generator planted."""

from typing import Literal

from pydantic import BaseModel, Field

from janett_ai.core.generate import PlantedFault
from janett_ai.core.ipv6.csv_import import Labels
from janett_ai.core.manual import ManualVerdict
from janett_ai.core.rules.model import Rule, Verdict

LABELS_REQUIREMENT = "IP6.*"  # the one row that scores a labeled capture against every IPv6 requirement


class RequirementScore(BaseModel):
    """How well the rules that cite a requirement found its planted packets.

    `inconclusive` counts the packets that only inconclusive findings flag. They count toward nothing else.
    """

    requirement: str
    planted: int
    detected: int
    false_alarms: int
    precision: float | None = None
    recall: float | None = None
    inconclusive: int = 0
    passed_clean: int = 0
    passed_faulty: int = 0


class Finding(BaseModel):
    """A claim that a requirement fails on certain packets, from a manual flag or the agent.

    An agent finding is `inconclusive` when none of its rule's citations checks out, and `reason` says why.
    """

    requirement: str
    packets: list[int] = Field(min_length=1)
    note: str = ""
    rule_id: str | None = None
    rule_version: int | None = None
    status: Literal["confirmed", "inconclusive"] = "confirmed"
    reason: str = ""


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
    return _rows(failing, planted)


def score_findings(
    findings: list[Finding], planted: list[PlantedFault] | None, passed: dict[str, set[int]] | None = None
) -> list[RequirementScore] | None:
    """Compares the packets that findings flag, per requirement, with planted packets.

    A packet that only inconclusive findings flag is left out of planted, detected, and false alarms,
    and counted in `inconclusive`. Returns `None` when `planted` is `None`, because there is no ground
    truth to score against.
    """
    if planted is None:
        return None
    flagged: dict[str, set[int]] = {}
    unsure: dict[str, set[int]] = {}
    for f in findings:
        (unsure if f.status == "inconclusive" else flagged).setdefault(f.requirement, set()).update(f.packets)
    return _rows(flagged, planted, unsure, passed)


def score_labels(
    flagged: set[int], labels: Labels, inconclusive: set[int] | None = None, passed: set[int] | None = None
) -> RequirementScore:
    """Compares flagged packets, across every IPv6 requirement, with a CSV's labels.

    `planted` is the number of noncompliant packets. A flagged packet that has no label
    counts as neither detected nor a false alarm. A labeled packet in `inconclusive` that
    isn't in `flagged` is left out of every count but `inconclusive`. A packet in `passed`
    counts in `passed_clean` when it is labeled compliant and in `passed_faulty` when it is
    labeled noncompliant; an unlabeled one counts in neither.
    """
    labeled = set(labels.labeled)
    flagged = flagged & labeled
    unsure = ((inconclusive or set()) - flagged) & labeled
    row = _score(LABELS_REQUIREMENT, set(labels.noncompliant), flagged, unsure)
    passed = (passed or set()) & labeled
    noncompliant = set(labels.noncompliant)
    row.passed_clean, row.passed_faulty = len(passed - noncompliant), len(passed & noncompliant)
    return row


def score_manual(verdicts: list[ManualVerdict], info: dict) -> list[RequirementScore] | None:
    """Scores a manual review against a capture's ground truth, or returns `None` when it has none.

    A fail scores like a flag. A pass on a packet with no planted fault for that requirement counts
    in `passed_clean`; a pass on a planted packet counts in `passed_faulty`. Packets the review leaves
    out count nothing. A labeled capture gets one `IP6.*` row over every verdict.

    `info` is a capture's `capture_info`: its `planted` faults and its `labels`.
    """
    fails = [
        Finding(requirement=v.requirement, packets=v.packets, note=v.reason) for v in verdicts if v.verdict == "fail"
    ]
    passes: dict[str, set[int]] = {}
    for v in verdicts:
        if v.verdict == "pass":
            passes.setdefault(v.requirement, set()).update(v.packets)
    if info["labels"] is not None:
        return [score_labels(_packets(fails), info["labels"], passed=set().union(*passes.values()))]
    return score_findings(fails, info["planted"], passes)


def _packets(findings: list[Finding]) -> set[int]:
    return {p for f in findings for p in f.packets}


def _score(requirement: str, want: set[int], got: set[int], unsure: set[int]) -> RequirementScore:
    """Scores `got` against `want`, after setting aside the packets in `unsure` that `got` leaves out."""
    unsure = unsure - got
    want = want - unsure
    detected, false_alarms = len(want & got), len(got - want)
    return RequirementScore(
        requirement=requirement,
        planted=len(want),
        detected=detected,
        false_alarms=false_alarms,
        precision=detected / (detected + false_alarms) if detected + false_alarms else None,
        recall=detected / len(want) if want else None,
        inconclusive=len(unsure),
    )


def _rows(
    flagged: dict[str, set[int]],
    planted: list[PlantedFault],
    unsure: dict[str, set[int]] | None = None,
    passed: dict[str, set[int]] | None = None,
) -> list[RequirementScore]:
    unsure = unsure or {}
    passed = passed or {}
    expected: dict[str, set[int]] = {}
    for p in planted:
        expected.setdefault(p.requirement, set()).update(p.packets)

    rows = []
    for requirement in sorted(expected.keys() | flagged.keys() | unsure.keys() | passed.keys()):
        want, got = expected.get(requirement, set()), flagged.get(requirement, set())
        ok = passed.get(requirement, set())
        if not want and not got and not unsure.get(requirement) and not ok:
            continue
        row = _score(requirement, want, got, unsure.get(requirement, set()))
        row.passed_clean, row.passed_faulty = len(ok - want), len(ok & want)
        rows.append(row)
    return rows
