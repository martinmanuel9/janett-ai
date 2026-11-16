import pytest

from janett_ai.core.agent.tools import TOOL_SPECS, AgentContext, call_tool, tools_for
from janett_ai.core.capture import read_pcap
from janett_ai.core.generate import Scenario, generate
from janett_ai.core.records import capture_records
from janett_ai.core.requirements import load_requirements
from janett_ai.core.rules.model import load_seed_rules
from janett_ai.core.skills import AGENT_TOOLS, load_builtin_skills
from janett_ai.core.store import Store

SKILL = next(s for s in load_builtin_skills() if s.name == "header-identification")
REQ = next(r for r in load_requirements() if r.id == "UC1.4")
SEED = next(r for r in load_seed_rules() if r.id == "SEED-LENGTH")


@pytest.fixture
def planted():
    return generate(Scenario(faults=["bad_length"]))[1]


@pytest.fixture
def ctx(tmp_path):
    pcap, _ = generate(Scenario(faults=["bad_length"]))
    records, non_dis = capture_records(read_pcap(pcap))
    store = Store(tmp_path / "t.db")
    yield AgentContext(store=store, capture_id=1, records=records, non_dis=non_dis, requirement=REQ, skill=SKILL)
    store.close()


def _draft(rule_id="AI-test-length", **over):
    rule = {
        "id": rule_id,
        "title": "Length matches",
        "cites": ["UC1.4"],
        "applies_to": SEED.applies_to,
        "kind": SEED.kind,
        "params": SEED.params.model_dump(),
    }
    return {**rule, **over}


def test_every_tool_has_a_spec_with_required():
    assert set(TOOL_SPECS) == set(AGENT_TOOLS)
    assert all("required" in s.parameters for s in TOOL_SPECS.values())
    assert [s.name for s in tools_for(SKILL)] == SKILL.tools


def test_capture_summary_counts(ctx):
    out = call_tool(ctx, "capture_summary", {})
    assert out["dis_packets"] == len(ctx.records)
    assert sum(out["pdu_types"].values()) == len(ctx.records)


def test_list_requirements(ctx):
    out = call_tool(ctx, "list_requirements", {})
    assert out["target"] == "UC1.4"
    assert [r["id"] for r in out["requirements"]] == SKILL.covers


def test_query_packets_filters_and_limits(ctx):
    out = call_tool(ctx, "query_packets", {"where": [{"field": "pdu_type", "op": "eq", "value": 1}], "limit": 5})
    assert out["matched"] >= 5
    assert len(out["rows"]) == 5
    assert all("index" in row for row in out["rows"])


def test_query_packets_unknown_field_is_error(ctx):
    out = call_tool(ctx, "query_packets", {"where": [{"field": "nope", "op": "eq", "value": 1}]})
    assert "unknown field" in out["error"]


def test_search_spec_without_spec(ctx):
    out = call_tool(ctx, "search_spec", {"query": "length"})
    assert out["excerpts"] == []
    assert "isn't mounted" in out["note"]


def test_propose_rule_saves_draft(ctx):
    out = call_tool(ctx, "propose_rule", {"rule": _draft(id="test-length", cites=["UC9.9"])})
    assert out["rule_id"].startswith("AI-")
    saved = [r for r in ctx.store.rules("draft") if r.id == out["rule_id"]]
    assert saved[0].cites == ["UC1.4"]


def test_propose_same_id_twice_gives_next_version(ctx):
    first = call_tool(ctx, "propose_rule", {"rule": _draft()})
    second = call_tool(ctx, "propose_rule", {"rule": _draft()})
    assert (first["version"], second["version"]) == (1, 2)
    assert ctx.proposed[first["rule_id"]].version == 2


def test_propose_rule_invalid_is_error(ctx):
    assert "invalid rule" in call_tool(ctx, "propose_rule", {"rule": {"id": "x"}})["error"]


def test_propose_rule_wrong_kind_is_error(ctx):
    ctx.skill = SKILL.model_copy(update={"rule_kinds": ["field"]})
    out = call_tool(ctx, "propose_rule", {"rule": _draft()})
    assert "isn't allowed" in out["error"]


def test_trial_run_unknown_rule_is_error(ctx):
    assert "error" in call_tool(ctx, "trial_run", {"rule_id": SEED.id})


def test_trial_run_is_provisional(ctx):
    rule_id = call_tool(ctx, "propose_rule", {"rule": _draft()})["rule_id"]
    out = call_tool(ctx, "trial_run", {"rule_id": rule_id})
    assert out["provisional"] is True
    assert out["outcome"] == "fail"
    assert rule_id not in {r.id for r in ctx.store.rules("approved")}


def test_finish_takes_packets_from_trial(ctx, planted):
    rule_id = call_tool(ctx, "propose_rule", {"rule": _draft()})["rule_id"]
    trial = call_tool(ctx, "trial_run", {"rule_id": rule_id})
    out = call_tool(ctx, "finish", {"findings": [{"rule_id": rule_id, "explanation": "bad"}], "summary": "done"})
    assert out == {"accepted": 1}
    finding = ctx.findings[0]
    assert finding.packets == trial["packets"] == planted[0].packets
    assert (finding.requirement, finding.rule_id, finding.rule_version, finding.note) == ("UC1.4", rule_id, 1, "bad")
    assert ctx.summary == "done"


def test_finish_allows_empty_findings(ctx):
    assert call_tool(ctx, "finish", {"findings": [], "summary": "clean"}) == {"accepted": 0}
    assert ctx.findings == []


def test_finish_rejects_untrialed_rule(ctx):
    rule_id = call_tool(ctx, "propose_rule", {"rule": _draft()})["rule_id"]
    out = call_tool(ctx, "finish", {"findings": [{"rule_id": rule_id, "explanation": "x"}], "summary": ""})
    assert "no failing trial" in out["error"]
    assert ctx.findings is None


def test_finish_rejects_unknown_rule(ctx):
    out = call_tool(ctx, "finish", {"findings": [{"rule_id": "AI-nope", "explanation": "x"}], "summary": ""})
    assert "error" in out


def test_disallowed_tool_is_error(ctx):
    ctx.skill = SKILL.model_copy(update={"tools": [t for t in SKILL.tools if t != "search_spec"]})
    out = call_tool(ctx, "search_spec", {"query": "x"})
    assert out == {"error": "tool search_spec isn't allowed by skill header-identification"}


def test_unknown_tool_is_error(ctx):
    assert "error" in call_tool(ctx, "rm_rf", {})


@pytest.mark.parametrize("name", AGENT_TOOLS)
@pytest.mark.parametrize(
    "args", [{"limit": "x"}, {"rule": 5, "findings": 3, "where": "x", "query": 1}, {}, "str", None]
)
def test_call_tool_never_raises(ctx, name, args):
    assert "error" in call_tool(ctx, name, args) or name in ("list_requirements", "capture_summary", "query_packets")
