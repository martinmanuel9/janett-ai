import pytest

from janett_ai.core.agent.loop import run_agent
from janett_ai.core.agent.tools import AgentContext
from janett_ai.core.capture import read_pcap
from janett_ai.core.generate import hello_world
from janett_ai.core.records import capture_records
from janett_ai.core.requirements import load_requirements
from janett_ai.core.skills import load_builtin_skills
from janett_ai.testing import ScriptedChat, rule_template

HELLO = [r.id for r in load_requirements("dis") if r.hello_world is not None]


@pytest.mark.parametrize("requirement_id", HELLO)
def test_scripted_chat_finds_each_hello_world_fault(store, requirement_id):
    req = next(r for r in load_requirements() if r.id == requirement_id)
    skill = next(s for s in load_builtin_skills() if requirement_id in s.covers)
    _, pcap, planted = hello_world(requirement_id)
    records, non_dis = capture_records(read_pcap(pcap))
    ctx = AgentContext(store=store, capture_id=1, records=records, non_dis=non_dis, requirement=req, skill=skill)
    steps = []
    result = run_agent(ScriptedChat(delay_s=0), ctx, lambda kind, content: steps.append((kind, content)))
    assert result.status == "done", result
    (finding,) = result.findings
    assert set(planted[0].packets) <= set(finding.packets)
    assert [c["result"].get("error") for k, c in steps if k == "tool"] == [None, None, None, None]


def test_scripted_chat_finishes_without_a_template(tmp_path, ctx):
    assert rule_template("UC2.3") is None
    ctx.requirement = next(r for r in load_requirements() if r.id == "UC2.3")
    result = run_agent(ScriptedChat(delay_s=0), ctx, lambda *_: None)
    assert result.status == "done" and result.findings == []


def test_scripted_chat_reads_its_delay(monkeypatch):
    monkeypatch.setenv("JANETT_SCRIPTED_DELAY_S", "0.5")
    assert ScriptedChat().delay_s == 0.5
    monkeypatch.delenv("JANETT_SCRIPTED_DELAY_S")
    assert ScriptedChat().delay_s == 0


def test_scripted_chat_finds_the_ip6_2_hello_world_from_a_failing_trial(ctx6):
    from janett_ai.core.ipv6.generate import ipv6_hello_world
    from janett_ai.core.score import score_findings
    from janett_ai.core.spec import index_rfcs

    index_rfcs(ctx6.store)
    *_, planted = ipv6_hello_world("IP6.2")
    steps = []
    result = run_agent(ScriptedChat(delay_s=0), ctx6, lambda kind, content: steps.append((kind, content)))
    assert result.status == "done", result
    tools = [c for k, c in steps if k == "tool"]
    assert [c["name"] for c in tools] == ["search_spec", "propose_rule", "trial_run", "finish"]
    assert [c["result"].get("error") for c in tools] == [None, None, None, None]
    assert tools[2]["result"]["outcome"] == "fail"
    (finding,) = result.findings
    assert finding.packets == tools[2]["result"]["packets"]
    assert finding.status == "confirmed"
    (citation,) = tools[1]["arguments"]["citations"]
    assert citation["chunk_id"] in {p["chunk_id"] for p in tools[0]["result"]["passages"]}
    (row,) = score_findings(result.findings, planted)
    assert row.recall == 1.0 and row.false_alarms == 0


def test_scripted_ipv6_templates_are_ipv6_rules():
    template = rule_template("IP6.2")
    assert template["protocol"] == "ipv6"
    assert template["params"]["field"] == "hop_limit"
    assert rule_template("UC1.4").get("protocol", "dis") == "dis"


def test_scripted_dis_run_cites_an_indexed_passage(ctx):
    from tests.agent_turns import index_invented_spec

    index_invented_spec(ctx.store)
    steps = []
    result = run_agent(ScriptedChat(delay_s=0), ctx, lambda kind, content: steps.append((kind, content)))
    tools = [c for k, c in steps if k == "tool"]
    assert [c["result"].get("error") for c in tools] == [None, None, None, None]
    assert tools[1]["arguments"]["citations"][0]["chunk_id"] == "p1#1"
    (finding,) = result.findings
    assert finding.status == "confirmed"


def test_scripted_chat_answers_the_expectation_turn(ctx):
    from janett_ai.core.agent.roles import RunSettings, run_roles
    from janett_ai.testing import EXPECTATION
    from tests.agent_turns import index_invented_spec

    index_invented_spec(ctx.store)
    steps = []
    result = run_roles(
        ScriptedChat(delay_s=0),
        None,
        ctx,
        RunSettings(observer_budget=1),
        record=lambda kind, content, role, round: steps.append((kind, content)),
    )
    assert result.status == "done" and result.findings
    (expectation,) = [c for k, c in steps if k == "expectation"]
    assert expectation["text"] == f"{EXPECTATION} See [p1#1]."
    assert "component_error" not in [k for k, _ in steps]
