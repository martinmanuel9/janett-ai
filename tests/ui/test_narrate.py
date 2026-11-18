"""Narration templates, canvas state, the why chain, and score explanations."""

import json

from janett_ai.core.agent.components import COMPONENT_LABELS
from janett_ai.core.provider import FakeChatProvider
from janett_ai.ui import narrate
from tests.agent_turns import expect, happy_turns
from tests.api.test_app import _generate, _start_agent, _wait_agent, make  # noqa: F401
from tests.ui.test_janett_ui import ui  # noqa: F401


def tool(step, name, arguments, result):
    return {"step": step, "kind": "tool", "content": {"name": name, "arguments": arguments, "result": result}}


def model(step, text="", thinking="", calls=()):
    content = {"text": text, "thinking": thinking, "tool_calls": list(calls)}
    return {"step": step, "kind": "model", "content": content}


def call(name, arguments=None):
    return {"id": "c1", "name": name, "arguments": arguments or {}}


# Headline templates


def test_model_with_tool_calls():
    card = narrate.narrate_step(model(1, "Start here.", calls=[call("capture_summary"), call("query_packets")]))
    assert card["key"] == "1" and card["kind"] == "model" and card["actor"] == "ai"
    assert card["headline"] == "Decided to call capture_summary, query_packets"
    assert card["reasoning"] == "Start here."
    assert card["evidence"] == []


def test_model_without_tool_calls():
    card = narrate.narrate_step(model(2, "Nothing to add."))
    assert card["headline"] == "Replied without calling a tool"
    assert card["actor"] == "ai"


def test_model_reasoning_includes_thinking():
    card = narrate.narrate_step(model(1, "Answer.", thinking="Hmm.", calls=[call("finish")]))
    assert "Hmm." in card["reasoning"] and "Answer." in card["reasoning"]
    assert narrate.narrate_step(model(1, calls=[call("finish")]))["reasoning"] is None


def test_list_requirements():
    result = {"target": {"id": "UC1.4", "title": "Length", "text": "t"}, "context": [], "note": "n"}
    card = narrate.narrate_step(tool(3, "list_requirements", {}, result))
    assert card["headline"] == "Read the target requirement: UC1.4, Length"
    assert card["actor"] == "code" and card["reasoning"] is None


def test_capture_summary():
    result = {
        "dis_packets": 120,
        "non_dis": 2,
        "pdu_types": {"1": 120},
        "senders": [{"src": "10.0.0.1", "packets": 100}, {"src": "10.0.0.2", "packets": 20}],
        "exercise_ids": {"1": 120},
        "protocol_versions": {"6": 120},
        "first_ts_ns": 1,
        "last_ts_ns": 2,
    }
    card = narrate.narrate_step(tool(4, "capture_summary", {}, result))
    assert card["headline"] == "Looked at the capture: 120 DIS packets from 2 senders"
    assert card["actor"] == "code"


def test_query_packets_with_conditions():
    args = {"where": [{"field": "pdu_type", "op": "==", "value": 1}, {"field": "length", "op": ">", "value": 5}]}
    card = narrate.narrate_step(tool(5, "query_packets", args, {"matched": 7, "rows": [{"index": 3}, {"index": 9}]}))
    assert (
        card["headline"]
        == "Searched the packets: 7 match PDU type equals 1 and declared length (bytes) is greater than 5"
    )
    assert {"label": "Packet", "value": "3"} in card["evidence"]
    assert {"label": "Field", "value": "pdu_type"} in card["evidence"]


def test_query_packets_conditions_read_as_plain_language():
    """D28: the headline uses field labels and operator phrases, never raw identifiers."""
    args = {
        "where": [
            {"field": "protocol_version", "op": "eq", "value": 6},
            {"field": "exercise_id", "op": "ne", "value": 0},
            {"field": "status_lvc", "op": "in", "value": [0, 1]},
            {"field": "length", "op": "lt", "value": 12},
        ]
    }
    card = narrate.narrate_step(tool(5, "query_packets", args, {"matched": 2, "rows": []}))
    assert card["headline"] == (
        "Searched the packets: 2 match protocol version equals 6 and exercise ID doesn't equal 0"
        " and LVC is one of 0, 1 and declared length (bytes) is less than 12"
    )
    assert "protocol_version" not in card["headline"] and " eq " not in card["headline"]


def test_query_packets_without_conditions():
    card = narrate.narrate_step(tool(5, "query_packets", {"fields": ["length"]}, {"matched": 4, "rows": []}))
    assert card["headline"] == "Searched the packets: 4 match all packets"
    assert {"label": "Field", "value": "length"} in card["evidence"]


def test_search_spec_found_and_not_mounted():
    found = narrate.narrate_step(
        tool(6, "search_spec", {"query": "pdu length"}, {"excerpts": [{"page": 1, "text": "x"}] * 3})
    )
    assert found["headline"] == "Searched the DIS standard for “pdu length”: 3 excerpts"
    missing = narrate.narrate_step(tool(6, "search_spec", {"query": "q"}, {"excerpts": [], "note": "not mounted"}))
    assert missing["headline"] == "Tried to search the DIS standard, but it isn't mounted"
    assert missing["actor"] == "code"


def test_propose_rule_saved():
    args = {"rule": {"id": "uc14-len", "title": "Length matches"}}
    card = narrate.narrate_step(tool(7, "propose_rule", args, {"rule_id": "AI-uc14-len", "version": 1}))
    assert card["headline"] == "Proposed rule AI-uc14-len: Length matches"
    assert card["actor"] == "ai"
    assert {"label": "Rule", "value": "AI-uc14-len"} in card["evidence"]


def test_failed_propose_rule_is_still_the_ai():
    card = narrate.narrate_step(tool(7, "propose_rule", {"rule": {}}, {"error": "kind 'x' isn't allowed"}))
    assert card["headline"] == "propose_rule returned an error: kind 'x' isn't allowed"
    assert card["actor"] == "ai" and card["evidence"] == []


def test_format_seconds():
    assert narrate.format_seconds(140) == "2 min 20 s"
    assert narrate.format_seconds(45) == "45 s"
    assert narrate.format_seconds(None) == "—"
    assert narrate.format_seconds(60.4) == "1 min 0 s"


def test_trial_run_fail_and_pass():
    fail = {"provisional": True, "outcome": "fail", "checked": 120, "failed": 3, "packets": [4, 8, 9], "detail": "d"}
    card = narrate.narrate_step(tool(8, "trial_run", {"rule_id": "AI-x"}, fail))
    assert card["headline"] == "Tested AI-x: it failed on 3 of 120 packets"
    assert card["actor"] == "code"
    assert [e["value"] for e in card["evidence"]] == ["4", "8", "9", "AI-x", "fail"]
    ok = {**fail, "outcome": "pass", "failed": 0, "packets": []}
    assert narrate.narrate_step(tool(8, "trial_run", {"rule_id": "AI-x"}, ok))["headline"] == (
        "Tested AI-x: it passed on all 120 packets"
    )


def test_finish():
    assert narrate.narrate_step(tool(9, "finish", {}, {"accepted": 2}))["headline"] == "Finished with 2 findings"
    assert narrate.narrate_step(tool(9, "finish", {}, {"accepted": 1}))["headline"] == "Finished with 1 finding"
    assert narrate.narrate_step(tool(9, "finish", {}, {"accepted": 0}))["headline"] == "Finished with no findings"
    assert narrate.narrate_step(tool(9, "finish", {}, {"accepted": 1, "clauses": 3}))["headline"] == (
        "Finished with 1 finding, covering 3 clauses"
    )
    assert (
        narrate.narrate_step(tool(9, "finish", {}, {"accepted": 0, "clauses": 2, "inconclusive": 1}))["headline"]
        == "Finished with no findings, covering 2 clauses; 1 failing rule it didn't report became inconclusive"
    )


def test_expectation_with_clauses_lists_them_first():
    step = {"step": 4, "kind": "expectation", "content": {"text": "Compliant packets.", "clauses": ["A.", "B."]}}
    card = narrate.narrate_step(step)
    assert card["headline"] == "BAU split the requirement into 2 clauses and stated what it expects to see"
    assert card["reasoning"] == "C1: A.\nC2: B.\n\nCompliant packets."


def test_tool_error_uses_first_line():
    card = narrate.narrate_step(tool(2, "trial_run", {"rule_id": "z"}, {"error": "rule 'z' wasn't proposed\nmore"}))
    assert card["headline"] == "trial_run returned an error: rule 'z' wasn't proposed"
    assert card["actor"] == "code" and card["evidence"] == []


def test_error_step():
    card = narrate.narrate_step({"step": 10, "kind": "error", "content": {"message": "the model timed out"}})
    assert card["headline"] == "The run stopped: the model timed out"
    assert card["kind"] == "error" and card["actor"] is None


def test_unknown_tool_still_renders():
    card = narrate.narrate_step(tool(2, "mystery", {}, {"x": 1}))
    assert card["headline"] and card["actor"] == "code"


def test_large_result_caps_evidence_and_raw():
    rows = [{"index": i, "payload": "x" * 1000} for i in range(50)]
    args = {"where": [{"field": "pdu_type", "op": "==", "value": 1}], "fields": ["length"]}
    card = narrate.narrate_step(tool(5, "query_packets", args, {"matched": 50, "rows": rows}))
    assert len(card["evidence"]) <= 10
    assert any(e["value"].startswith("+") and "more" in e["value"] for e in card["evidence"])
    assert 0 < len(card["raw"]) <= 20_000
    assert json.loads(narrate.narrate_step(tool(5, "finish", {}, {"accepted": 0}))["raw"])["name"] == "finish"


def test_narrate_run_orders_steps():
    run = {"steps": [model(1, calls=[call("finish")]), tool(2, "finish", {}, {"accepted": 0})]}
    assert [c["key"] for c in narrate.narrate_run(run)] == ["1", "2"]
    assert narrate.narrate_run({"steps": []}) == []


# Contract with the components and the API


def _real_run(client):
    capture_id = _generate(client, faults=["bad_length"])["id"]
    run = _wait_agent(client, _start_agent(client, capture_id).json()["id"])
    assert run["status"] == "done", run
    return run


def test_real_run_feeds_step_timeline(make, ui):  # noqa: F811
    run = _real_run(make(chat=FakeChatProvider([expect(), *happy_turns()])))
    steps = narrate.narrate_run(run)
    lane = ("model", "tool", "error", "evidence", "expectation", "component_error")
    first_model = min(s["step"] for s in run["steps"] if s["kind"] == "model")
    controller = [s for s in run["steps"] if s["kind"] in lane and s["step"] >= first_model]
    assert [s["key"] for s in steps] == [str(s["step"]) for s in controller]
    headlines = [s["headline"] for s in steps]
    # BAU's expectation is part of the observer's brief, not the controller lane (D87).
    assert "BAU stated what it expects to see" not in headlines
    (brief,) = narrate.narrate_brief(run).values()
    assert "BAU stated what it expects to see" in [c["headline"] for c in brief]
    assert "Proposed rule AI-uc14-len: Length matches" in headlines
    assert any(h.startswith("Tested AI-uc14-len: it failed on") for h in headlines)
    assert "Finished with 1 finding" in headlines
    assert ui.StepTimeline(id="t", steps=steps).steps == steps


def test_architecture_canvas_takes_canvas_state(ui):  # noqa: F811
    state = narrate.canvas_state(STEPS, "running")
    canvas = ui.ArchitectureCanvas(id="c", selected=None, **state)
    assert canvas.active == "execution" and canvas.counts == state["counts"]


# Canvas state


def _step(n, kind, component, content=None, role="controller"):
    return {"step": n, "kind": kind, "role": role, "round": 1, "component": component, "content": content or {}}


def _mark(n, kind, component, role="controller"):
    return _step(n, kind, component, {"component": component}, role)


STEPS = [
    _mark(1, "component_start", "monitoring"),
    _step(2, "tool", "monitoring", {"name": "capture_summary", "arguments": {}, "result": {}}),
    _mark(3, "component_end", "monitoring"),
    _mark(4, "component_start", "rag"),
    _step(5, "evidence", "rag", {"items": []}),
    _mark(6, "component_end", "rag"),
    _mark(7, "component_start", "bau"),
    _mark(8, "component_error", "bau"),
    _step(9, "model", "planning", {"tool_calls": []}),
    _step(10, "tool", "planning", {"name": "propose_rule", "arguments": {}, "result": {}}),
    _step(11, "policy_check", "policies", {"ok": True}),
    _mark(12, "component_start", "execution"),
    _step(13, "tool", "execution", {"name": "trial_run", "arguments": {}, "result": {}}),
]


def test_canvas_state_while_running_marks_the_open_component_active():
    state = narrate.canvas_state(STEPS, "running")
    assert state["active"] == "execution"
    # The beam comes from the component the run was in before.
    assert state["previous"] == "policies"
    assert state["failed"] == ["bau"]
    assert set(state["done"]) == {"monitoring", "rag", "planning", "policies"}


def test_canvas_state_when_finished_has_no_active_component():
    steps = [*STEPS, _mark(14, "component_end", "execution")]
    state = narrate.canvas_state(steps, "done")
    assert state["active"] is None and state["previous"] is None
    assert set(state["done"]) == {"monitoring", "rag", "planning", "policies", "execution"}
    assert state["failed"] == ["bau"]


def test_canvas_state_puts_an_errored_component_in_failed():
    steps = [_mark(1, "component_start", "rag"), _mark(2, "component_error", "rag")]
    state = narrate.canvas_state(steps, "running")
    assert state["failed"] == ["rag"] and "rag" not in state["done"]
    # A later round that finishes the component clears the failure.
    later = [*steps, _mark(3, "component_start", "rag"), _mark(4, "component_end", "rag")]
    assert narrate.canvas_state(later, "done")["failed"] == []


def test_canvas_state_while_planning_lights_planning():
    # Planning and Policies record no transitions, so a running run between components is planning.
    steps = [*STEPS, _mark(14, "component_end", "execution")]
    state = narrate.canvas_state(steps, "running")
    assert state["active"] == "planning" and state["previous"] == "execution"
    assert narrate.canvas_state([], "running")["active"] is None


def test_canvas_state_counts_with_units():
    observation = _step(15, "observation", "bau", {}, role="observer")
    search = _step(16, "tool", "rag", {"name": "search_spec", "arguments": {}, "result": {}})
    finish = _step(17, "tool", "execution", {"name": "finish", "arguments": {}, "result": {}})
    counts = narrate.canvas_state([*STEPS, observation, observation, search, finish], "done")["counts"]
    assert counts == {
        "monitoring": "1 read",
        "rag": "2 lookups",
        "bau": "2 reviews",
        "planning": "1 draft",
        "policies": "1 check",
        "execution": "1 trial run",
    }
    assert narrate.canvas_state([], "running")["counts"] == {}


def test_canvas_state_derives_a_missing_component():
    steps = [{"step": 1, "kind": "policy_check", "role": "controller", "round": 1, "content": {}}]
    assert narrate.canvas_state(steps, "done")["counts"] == {"policies": "1 check"}


def test_narrate_controller_filters_by_component():
    run = {
        "steps": [
            _step(1, "evidence", "rag", {"items": []}),
            _step(2, "model", "planning", {"tool_calls": []}),
            _step(3, "tool", "rag", {"name": "search_spec", "arguments": {"query": "x"}, "result": {}}),
        ]
    }
    # Step 1 comes before the round's first model turn, so it's the observer's brief (D87).
    cards = narrate.narrate_controller(run, component="rag")
    assert [c["key"] for c in cards] == ["round-1", "3"]
    assert narrate.narrate_controller(run, component="execution") == []


# Why chain

RULE = {
    "id": "AI-x",
    "version": 1,
    "status": "draft",
    "kind": "field",
    "title": "Length matches",
    "cites": ["UC1.4"],
    "params": {},
}
REQ = {"id": "UC1.4", "title": "Length", "text": "The PDU length field is correct."}
FINDING = {"requirement": "UC1.4", "packets": [4, 8], "note": "bad length", "rule_id": "AI-x", "rule_version": 1}


def _chain(rule=RULE, steps=()):
    run = {"skill_name": "uc14", "skill_version": 2, "steps": list(steps)}
    return narrate.why_chain(FINDING, run, REQ, [rule])


def test_why_chain_six_links_in_order():
    trial = tool(
        3, "trial_run", {"rule_id": "AI-x"}, {"outcome": "fail", "checked": 120, "failed": 2, "packets": [4, 8]}
    )
    chain = _chain(steps=[trial])
    assert [link["stage"] for link in chain] == ["requirement", "skill", "rule", "trial", "packets", "approval"]
    assert all(set(link) == {"stage", "actor_label", "title", "detail"} for link in chain)
    assert "Not approved yet" in chain[5]["detail"]
    assert "UC1.4" in chain[0]["title"] and "length field" in chain[0]["detail"]
    assert "uc14" in chain[1]["detail"]
    assert "Length matches" in chain[2]["title"]
    assert "2 of 120" in chain[3]["detail"]
    assert "4" in chain[4]["detail"] and "8" in chain[4]["detail"]


def test_why_chain_approved_and_missing_trial():
    chain = _chain({**RULE, "status": "approved"})
    assert "Not approved yet" not in chain[5]["detail"] and "approved" in chain[5]["detail"].lower()
    assert len(chain) == 6 and chain[3]["detail"]


# Score explanations

ROW = {"requirement": "UC1.4", "planted": 2, "detected": 2, "false_alarms": 0, "precision": 1.0, "recall": 1.0}


def test_explain_score_recall():
    text = narrate.explain_score(ROW, "you")
    assert set(text) == {"recall", "precision", "false_alarms"}
    assert "found 2 of the 2 planted faults" in text["recall"]
    assert text["recall"].startswith("You ")
    assert narrate.explain_score(ROW, "the approved rules")["recall"].startswith("The approved rules ")


def test_explain_score_with_false_alarms_and_misses():
    row = {**ROW, "detected": 1, "false_alarms": 3, "precision": 0.25, "recall": 0.5}
    text = narrate.explain_score(row, "the agent")
    assert "1 of the 2" in text["recall"]
    assert "3" in text["false_alarms"] and "1 of 4" in text["precision"]


def test_explain_score_without_ground_truth():
    expected = dict.fromkeys(("recall", "precision", "false_alarms"), narrate.NO_GROUND_TRUTH)
    assert narrate.NO_GROUND_TRUTH == "This capture has no planted faults, so there's nothing to score against."
    assert narrate.explain_score(None, "you") == expected
    assert narrate.explain_score(dict.fromkeys(ROW) | {"requirement": "UC1.4"}, "you") == expected


def test_explain_score_nothing_flagged():
    row = {**ROW, "detected": 0, "false_alarms": 0, "precision": None, "recall": 0.0}
    text = narrate.explain_score(row, "you")
    assert "found 0 of the 2" in text["recall"]
    assert "no flags" in text["precision"].lower()


def test_explain_score_with_one_planted_fault():
    one = {**ROW, "planted": 1, "detected": 1, "false_alarms": 0, "precision": 1.0, "recall": 1.0}
    assert narrate.explain_score(one, "you")["recall"] == "You found the planted fault."
    missed = {**one, "detected": 0, "precision": None, "recall": 0.0}
    assert narrate.explain_score(missed, "the agent")["recall"] == "The agent missed the planted fault."


def test_explain_score_with_nothing_planted():
    row = {**ROW, "planted": 0, "detected": 0, "false_alarms": 0, "precision": None, "recall": None}
    text = narrate.explain_score(row, "you")
    assert text["recall"] == "No fault was planted for this requirement, so recall isn't defined."
    assert "0 of the 0" not in " ".join(text.values())


def test_percent():
    assert narrate.percent(None) is None
    assert narrate.percent(0.666) == 67
    assert narrate.percent(1.0) == 100


# Compare summary


def _side(recall, seconds, **over):
    return {
        "planted": 1,
        "detected": int(recall),
        "false_alarms": 0,
        "precision": 1.0,
        "recall": recall,
        "seconds": seconds,
        **over,
    }


def test_compare_summary():
    row = {"requirement": "UC1.4", "title": "Length", "manual": _side(0.0, 11), "ai": _side(1.0, 21), "rules": None}
    assert narrate.compare_summary(row) == (
        "On UC1.4, the agent found the planted fault in 21 s; manual review missed it (11 s)."
    )


def test_compare_summary_not_run_variants():
    base = {"requirement": "UC1.4", "title": "Length", "rules": None}
    both = narrate.compare_summary({**base, "manual": None, "ai": None})
    assert both == "On UC1.4, neither the agent nor manual review has run."
    ai_only = narrate.compare_summary({**base, "manual": None, "ai": _side(1.0, 21)})
    assert ai_only == "On UC1.4, the agent found the planted fault in 21 s; manual review hasn't run."
    manual_only = narrate.compare_summary({**base, "manual": _side(1.0, 140), "ai": None})
    assert manual_only == "On UC1.4, the agent hasn't run; manual review found the planted fault in 2 min 20 s."


def test_compare_summary_with_nothing_planted():
    nothing = {"planted": 0, "detected": 0, "false_alarms": 0, "precision": None, "recall": None}
    row = {
        "requirement": "UC1.5",
        "title": "LVC",
        "manual": {**nothing, "seconds": 11},
        "ai": {**nothing, "false_alarms": 2, "precision": 0.0, "seconds": 21},
        "rules": None,
    }
    assert narrate.compare_summary(row) == (
        "On UC1.5, the agent raised 2 false alarms (21 s); manual review raised no flags (11 s)."
        " No fault was planted for UC1.5."
    )


def test_compare_summary_without_ground_truth():
    none = {"planted": None, "detected": None, "false_alarms": None, "precision": None, "recall": None}
    row = {
        "requirement": "UC1.4",
        "title": "L",
        "manual": {**none, "seconds": 11},
        "ai": {**none, "seconds": 21},
        "rules": None,
    }
    text = narrate.compare_summary(row)
    assert "21 s" in text and "11 s" in text and "planted" in text


# Readable rules and packet columns


def _seed_rules() -> dict[str, dict]:
    from janett_ai.core.rules.model import load_seed_rules

    return {r.id: r.model_dump() for r in load_seed_rules() if r.protocol == "dis"}


def test_describe_rule_reads_every_seed_rule():
    expected = {
        "SEED-VERSION": "Protocol version must equal 7.",
        "SEED-VERSION-CONSISTENT": "Each site / app / entity has one protocol version.",
        "SEED-EXERCISE": "Exercise ID must not equal 0.",
        "SEED-FAMILY": "Protocol family must equal expected family.",
        "SEED-LENGTH": "Declared length (bytes) must equal captured length (bytes).",
        "SEED-SITE-APP": "Each site / app has one sender.",
        "SEED-ENTITY-ID": "Each site / app / entity has one sender.",
    }
    rules = _seed_rules()
    assert set(rules) == set(expected)
    for rule_id, sentence in expected.items():
        assert narrate.describe_rule(rules[rule_id])["sentence"] == sentence, rule_id


def test_describe_rule_parts():
    rules = _seed_rules()
    length = narrate.describe_rule(rules["SEED-LENGTH"])
    assert length["applies_to"] == "All PDUs"
    assert length["author"] == "Seed" and length["status"] == "Approved"
    assert length["cites"] == ["UC1.4"]
    assert length["kind_label"]
    assert narrate.describe_rule(rules["SEED-SITE-APP"])["applies_to"] == "Entity State PDUs"


def _field_rule(op, value, **over):
    return {
        "id": "AI-x",
        "kind": "field",
        "params": {"field": "pdu_type", "op": op, "value": value},
        "applies_to": None,
        "status": "draft",
        "author": "llm",
        "cites": ["UC1.3"],
        **over,
    }


def test_describe_rule_field_ops():
    assert narrate.describe_rule(_field_rule("eq", 1))["sentence"] == "PDU type must equal 1."
    assert narrate.describe_rule(_field_rule("lt", 9))["sentence"] == "PDU type must be less than 9."
    assert narrate.describe_rule(_field_rule("gt", 0))["sentence"] == "PDU type must be greater than 0."
    assert narrate.describe_rule(_field_rule("in", [1, 2, 3]))["sentence"] == "PDU type must be one of 1, 2, 3."
    assert narrate.describe_rule(_field_rule("range", [1, 72]))["sentence"] == "PDU type must be between 1 and 72."
    assert narrate.describe_rule(_field_rule("eq", 1))["author"] == "AI"


def test_describe_rule_uniqueness_with_a_higher_limit():
    rule = {
        "kind": "uniqueness",
        "params": {"key": ["entity_site"], "distinct": "src", "max_distinct": 3},
        "applies_to": [1, 2],
        "status": "reviewed",
        "author": "llm",
        "cites": ["UC2.1"],
    }
    described = narrate.describe_rule(rule)
    assert described["sentence"] == "Each site has at most 3 sender values."
    assert described["applies_to"] == "Entity State and Fire PDUs"


def test_field_labels_cover_every_field():
    from janett_ai.core.records import FIELDS

    assert set(FIELDS) <= set(narrate.FIELD_LABELS)
    assert narrate.FIELD_LABELS["length"] == "Declared length (bytes)"
    assert narrate.FIELD_LABELS["status_lvc"] == "LVC"
    assert narrate.FIELD_LABELS["index"] == "#"


def test_packet_columns_follow_the_fields():
    columns = narrate.packet_columns(["index", "src", "length"], False)
    assert [c["field"] for c in columns] == ["index", "src", "length"]
    assert [c["headerName"] for c in columns] == ["#", "Sender", "Declared length (bytes)"]
    assert columns[2]["filter"] == "agNumberColumnFilter"
    assert columns[1]["filter"] != "agNumberColumnFilter"
    assert all("font-mono" in c["cellClass"] for c in columns)


def test_packet_columns_show_all_keeps_the_chosen_fields_first():
    from janett_ai.core.records import FIELDS

    columns = narrate.packet_columns(["index", "length"], True)
    assert [c["field"] for c in columns][:2] == ["index", "length"]
    assert {c["field"] for c in columns} == set(FIELDS)


def test_describe_rule_keeps_acronyms_mid_sentence():
    rule = {"kind": "cross_field", "params": {"left": "status_lvc", "right": "exercise_id"}, "status": "draft"}
    assert narrate.describe_rule(rule)["sentence"] == "LVC must equal exercise ID."
    unique = {"kind": "uniqueness", "params": {"key": ["entity_site"], "distinct": "pdu_type"}, "status": "draft"}
    assert narrate.describe_rule(unique)["sentence"] == "Each site has one PDU type."


def test_packet_columns_name_pdu_types():
    (column,) = narrate.packet_columns(["pdu_type"], False)
    assert column["refData"]["1"] == "Entity State (1)"
    assert column["filter"] == "agNumberColumnFilter"


# IPv6


def _ipv6_seed_rules() -> dict[str, dict]:
    from janett_ai.core.rules.model import load_seed_rules

    return {r.id: r.model_dump() for r in load_seed_rules() if r.protocol == "ipv6"}


def test_describe_rule_reads_every_ipv6_seed_rule():
    expected = {
        "SEED6-VERSION": "IP version must equal 6.",
        "SEED6-TRAFFIC-CLASS": "Traffic class must be between 0 and 255.",
        "SEED6-FLOW-LABEL": "Flow label must be between 0 and 1048575.",
        "SEED6-HOP-LIMIT": "Hop limit must be between 0 and 255.",
        "SEED6-SRC-NOT-MULTICAST": "Source address must not be multicast.",
        "SEED6-PAYLOAD-LENGTH": "Payload length (bytes) must equal captured payload length (bytes).",
        "SEED6-NEXT-HEADER": "Next header after extensions must equal upper-layer protocol.",
    }
    rules = _ipv6_seed_rules()
    assert set(rules) == set(expected)
    for rule_id, sentence in expected.items():
        assert narrate.describe_rule(rules[rule_id])["sentence"] == sentence, rule_id
    assert narrate.describe_rule(rules["SEED6-VERSION"])["applies_to"] == "All packets"


def test_ipv6_field_labels_read_well_mid_sentence():
    from janett_ai.core.ipv6.fields import IPV6_FIELDS

    assert set(IPV6_FIELDS) <= set(narrate.FIELD_LABELS)
    assert narrate.FIELD_LABELS["hop_limit"] == "Hop limit"
    assert narrate.FIELD_LABELS["flow_label"] == "Flow label"
    assert narrate.FIELD_LABELS["src_is_multicast"] == "Source is multicast"
    assert narrate.FIELD_LABELS["final_next_header"] == "Next header after extensions"
    # A field that the agent searches reads in lowercase, but ICMPv6 keeps its capitals.
    args = {"where": [{"field": "icmp_type", "op": "eq", "value": 128}, {"field": "hop_limit", "op": "gt", "value": 1}]}
    card = narrate.narrate_step(tool(5, "query_packets", args, {"matched": 2, "rows": []}))
    assert card["headline"] == "Searched the packets: 2 match ICMPv6 type equals 128 and hop limit is greater than 1"


def test_not_evaluated_phrase_names_the_missing_field():
    assert narrate.not_evaluated(3, "3 not evaluated: captured_payload_length is missing") == (
        "3 not evaluated (missing captured payload length)"
    )
    assert narrate.not_evaluated(1, "2 checked, none failed; 1 not evaluated: hop_limit is missing") == (
        "1 not evaluated (missing hop limit)"
    )
    two = "4 not evaluated: final_next_header, upper_protocol are missing"
    assert (
        narrate.not_evaluated(4, two)
        == "4 not evaluated (missing next header after extensions and upper-layer protocol)"
    )
    assert narrate.not_evaluated(0, "2 checked, none failed") is None
    assert narrate.not_evaluated(0, None) is None


def test_not_evaluated_phrase_comes_from_the_count_not_the_detail():
    # The count wins; a detail whose wording changed still gives the count.
    assert narrate.not_evaluated(2, "2 checked, none failed") == "2 not evaluated"
    assert narrate.not_evaluated(5, "3 not evaluated: hop_limit is missing") == "5 not evaluated (missing hop limit)"
    assert narrate.not_evaluated(0, "3 not evaluated: hop_limit is missing") is None
    # An agent step recorded before trial runs reported the count reads it from the detail.
    assert narrate.not_evaluated(None, "1 not evaluated: hop_limit is missing") == "1 not evaluated (missing hop limit)"
    assert narrate.not_evaluated(None, None) is None


def test_a_trial_that_evaluated_nothing_never_reads_as_a_pass():
    result = {
        "outcome": "not_evaluated",
        "checked": 0,
        "failed": 0,
        "not_evaluated": 3,
        "packets": [],
        "detail": "3 not evaluated: hop_limit is missing",
    }
    card = narrate.narrate_step(tool(8, "trial_run", {"rule_id": "AI-x"}, result))
    assert card["headline"] == "Tested AI-x: it checked no packet; 3 not evaluated (missing hop limit)"
    assert "passed" not in card["headline"]
    assert {"label": "Outcome", "value": "not evaluated"} in card["evidence"]
    partly = {
        **result,
        "outcome": "pass",
        "checked": 9,
        "detail": "9 checked, none failed; 3 not evaluated: hop_limit is missing",
    }
    card = narrate.narrate_step(tool(8, "trial_run", {"rule_id": "AI-x"}, partly))
    assert card["headline"] == "Tested AI-x: it passed on all 9 packets it checked; 3 not evaluated (missing hop limit)"


def test_rfc_search_cites_sections():
    excerpts = [{"page": "8200 §3", "text": "x"}, {"page": "4291 §2.7", "text": "y"}]
    card = narrate.narrate_step(tool(6, "search_spec", {"query": "hop limit"}, {"excerpts": excerpts}))
    assert card["headline"] == "Searched the IPv6 RFCs for “hop limit”: 2 excerpts"
    assert {"label": "Source", "value": "RFC 8200 §3"} in card["evidence"]
    assert {"label": "Source", "value": "RFC 4291 §2.7"} in card["evidence"]
    dis = narrate.narrate_step(tool(6, "search_spec", {"query": "q"}, {"excerpts": [{"page": 12, "text": "x"}]}))
    assert {"label": "Page", "value": "12"} in dis["evidence"]
    missing = {"excerpts": [], "note": "The IPv6 RFCs aren't indexed yet, so there's nothing to search."}
    card = narrate.narrate_step(tool(6, "search_spec", {"query": "q"}, missing))
    assert card["headline"] == "Tried to search the IPv6 RFCs, but they aren't indexed yet"


def _labeled_side(detected, planted=4, false_alarms=0, seconds=30):
    flagged = detected + false_alarms
    return {
        "planted": planted,
        "detected": detected,
        "false_alarms": false_alarms,
        "precision": detected / flagged if flagged else None,
        "recall": detected / planted if planted else None,
        "seconds": seconds,
    }


def test_compare_summary_for_a_labeled_capture():
    row = {"requirement": "IP6.*", "title": "All IPv6 checks", "manual": None, "ai": _labeled_side(3), "rules": None}
    assert narrate.compare_summary(row) == (
        "On all IPv6 checks, the agent found 3 of the 4 noncompliant packets (30 s); manual review hasn't run."
        " The score comes from the CSV's labels, with unlabeled packets left out."
        " The labels cover all five IPv6 checks. A check of one requirement can find only the packets that break it."
    )
    guided = narrate.compare_summary(row, "IP6.1")
    assert guided.endswith(
        "The labels cover all five IPv6 checks. A check of IP6.1 alone can find only the packets that break IP6.1."
    )
    said = narrate.explain_score(_labeled_side(3), "the agent", labeled=True)
    assert said["recall"] == "The agent found 3 of the 4 noncompliant packets."
    assert "planted" not in " ".join(said.values())


def test_search_spec_passages_cite_their_source():
    passages = [
        {"chunk_id": "8200 §3#2", "source": "RFC 8200 §3", "text": "x"},
        {"chunk_id": "4291 §2.7#1", "source": "RFC 4291 §2.7", "text": "y"},
    ]
    card = narrate.narrate_step(tool(6, "search_spec", {"query": "hop limit"}, {"passages": passages}))
    assert card["headline"] == "Searched the IPv6 RFCs for “hop limit”: 2 passages"
    assert {"label": "Source", "value": "RFC 8200 §3"} in card["evidence"]
    assert {"label": "Source", "value": "RFC 4291 §2.7"} in card["evidence"]
    dis = narrate.narrate_step(
        tool(
            6, "search_spec", {"query": "q"}, {"passages": [{"chunk_id": "p12#1", "source": "DIS p. 12", "text": "x"}]}
        )
    )
    assert dis["headline"] == "Searched the DIS standard for “q”: 1 passage"
    assert {"label": "Source", "value": "DIS p. 12"} in dis["evidence"]
    missing = {"passages": [], "note": "The IPv6 RFCs aren't indexed yet, so there's nothing to search."}
    card = narrate.narrate_step(tool(6, "search_spec", {"query": "q"}, missing))
    assert card["headline"] == "Tried to search the IPv6 RFCs, but they aren't indexed yet"


# Observer and controller narration


def _obs(**over):
    base = {
        "round": 1,
        "packet": 7,
        "rule_id": "AI-x",
        "rule_version": 1,
        "outcome": "fail",
        "assessment": "agree",
        "explanation": "The length field is wrong.",
        "citations": [],
        "fields": [],
        "initial": None,
        "critique": None,
    }
    return {**base, **over}


def test_narrate_observation_labels():
    card = narrate.narrate_observation(_obs())
    assert (card["packet"], card["outcome_label"], card["assessment_label"]) == (7, "Rule says fail", "Agrees")
    assert card["explanation"] == "The length field is wrong."
    assert card["critic"] is None and card["revised"] is None
    labels = {
        (o, a): narrate.narrate_observation(_obs(outcome=o, assessment=a))
        for o in ("pass", "not_evaluated")
        for a in ("dispute", "unsupported", "error")
    }
    assert labels[("pass", "dispute")]["outcome_label"] == "Rule says pass"
    assert labels[("not_evaluated", "dispute")]["outcome_label"] == "Rule says not evaluated"
    assert [labels[("pass", a)]["assessment_label"] for a in ("dispute", "unsupported", "error")] == [
        "Disputes",
        "Unsupported",
        "Error",
    ]


def test_narrate_observation_critic_and_revision():
    critique = {"stance": "challenge", "reason": "Check the quote.", "citations": []}
    card = narrate.narrate_observation(
        _obs(assessment="dispute", critique=critique, initial={"assessment": "agree", "explanation": "First."})
    )
    assert card["critic"] == {"stance_label": "Challenges", "reason": "Check the quote.", "citations": []}
    assert card["revised"] == {"initial_label": "Agrees", "initial_explanation": "First."}
    upheld = narrate.narrate_observation(_obs(critique={**critique, "stance": "uphold"}))
    assert upheld["critic"]["stance_label"] == "Upholds"
    assert upheld["revised"] is None


def test_narrate_decision_labels_and_card():
    labels = {
        action: narrate.narrate_decision({"round": 1, "action": action, "reason": "Because.", "final": False})
        for action in ("accept", "revise_rule", "rerun_observer", "stop")
    }
    assert [labels[a]["headline"] for a in labels] == [
        "Decision: Accept",
        "Decision: Revise the rule",
        "Decision: Re-run the observer",
        "Decision: Stop",
    ]
    card = labels["accept"]
    assert card["reasoning"] == "Because." and card["actor"] == "ai" and card["key"] == "decision-1"


def test_narrate_controller_groups_steps_by_round_and_skips_observer_steps():
    run = {
        "steps": [
            {"step": 1, "kind": "model", "role": "controller", "round": 1, "content": {"tool_calls": []}},
            {"step": 2, "kind": "observation", "role": "observer", "round": 1, "content": _obs()},
            {
                "step": 3,
                "kind": "decision",
                "role": "controller",
                "round": 1,
                "content": {"round": 1, "action": "revise_rule", "reason": "Fix it.", "final": False},
            },
            {"step": 4, "kind": "model", "role": "controller", "round": 2, "content": {"tool_calls": []}},
        ],
        "decisions": [{"round": 1, "action": "revise_rule", "reason": "Fix it.", "final": False}],
    }
    cards = narrate.narrate_controller(run)
    assert [c["headline"] for c in cards] == [
        "Round 1",
        "Replied without calling a tool",
        "Decision: Revise the rule",
        "Round 2",
        "Replied without calling a tool",
    ]
    assert len({c["key"] for c in cards}) == len(cards)
    assert [s["key"] for s in narrate.narrate_run(run)] == ["1", "4"]


def test_explain_score_mentions_inconclusive_only_above_zero():
    assert "inconclusive" not in narrate.explain_score(ROW, "the agent")
    said = narrate.explain_score({**ROW, "inconclusive": 2}, "the agent")
    assert "2 packets" in said["inconclusive"] and "inconclusive" in said["inconclusive"]
    assert "1 packet " in narrate.explain_score({**ROW, "inconclusive": 1}, "the agent")["inconclusive"]


def test_every_component_has_details():
    assert set(narrate.COMPONENT_DETAILS) == set(COMPONENT_LABELS)
    for component, detail in narrate.COMPONENT_DETAILS.items():
        assert set(detail) == {"title", "actor_label", "what", "inputs", "outputs"}
        assert detail["title"] == COMPONENT_LABELS[component]
        assert detail["actor_label"] in ("AI proposes", "Code decides")
    assert "Policy check" in narrate.COMPONENT_DETAILS["bau"]["what"]
    assert "citation" in narrate.COMPONENT_DETAILS["policies"]["what"]


def test_an_observation_without_its_policy_check_says_why():
    obs = {
        "round": 1,
        "packet": 2,
        "rule_id": "R",
        "rule_version": 1,
        "outcome": "fail",
        "assessment": "agree",
        "explanation": "x",
        "critique_error": "GPU at 65C: too hot to load a model",
    }
    assert narrate.narrate_observation(obs)["critic_error"] == "GPU at 65C: too hot to load a model"
    assert narrate.narrate_observation({**obs, "critique_error": None})["critic_error"] is None
