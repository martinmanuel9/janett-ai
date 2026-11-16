from datetime import UTC, datetime

from janett_ai.ui import agent
from janett_ai.ui.client import ApiError
from tests.ui.test_callbacks import FakeClient, text_of

NOW = datetime(2026, 11, 16, 12, 0, 37, tzinfo=UTC)


def model_step(n, text="", thinking="", calls=()):
    return {"step": n, "kind": "model", "content": {"text": text, "thinking": thinking, "tool_calls": list(calls)}}


def test_trace_view_each_kind():
    steps = [
        model_step(1, "Looking.", calls=[{"id": "a", "name": "get_packets", "arguments": {}}]),
        {"step": 2, "kind": "tool", "content": {"name": "get_packets", "arguments": {"n": 1}, "result": {"x": 1}}},
        {"step": 3, "kind": "error", "content": {"message": "boom"}},
    ]
    text = text_of(agent.trace_view(steps))
    assert "Looking." in text and "get_packets" in text and "boom" in text
    assert "Thinking" not in text


def test_trace_view_truncates_result():
    steps = [{"step": 1, "kind": "tool", "content": {"name": "t", "arguments": {}, "result": "y" * 3000}}]
    text = text_of(agent.trace_view(steps))
    assert "\\u2026" in text
    assert "y" * 1990 in text and "y" * 2001 not in text
    assert agent._truncate("z" * 3000) == "z" * 2000 + "\u2026"
    assert agent._truncate("z" * 2000) == "z" * 2000


def test_trace_view_thinking_only_when_present():
    text = text_of(agent.trace_view([model_step(1, "hi", thinking="hmm")]))
    assert "Thinking" in text and "hmm" in text


def test_status_line():
    created = "2026-11-16 12:00:00"
    steps = [model_step(1), model_step(2), {"step": 3, "kind": "tool", "content": {}}, model_step(4)]
    running = {"status": "running", "created": created, "steps": steps}
    assert agent.status_line(running, NOW) == "Running: step 3 of 15 · 37 s"
    done = {"status": "done", "seconds": 82.4567, "findings": [{}, {}]}
    assert agent.status_line(done) == "Done in 82 s · 2 findings"
    assert agent.status_line({"status": "done", "seconds": 5.0, "findings": [{}]}) == "Done in 5 s · 1 finding"
    assert agent.status_line({"status": "failed", "error": "Ollama is down"}) == "Failed: Ollama is down"
    assert agent.status_line({"status": "stopped", "error": "Stopped by the user."}) == "Stopped: Stopped by the user."


def test_findings_view_empty():
    text = text_of(agent.findings_view({"status": "done", "findings": [], "summary": "", "score": None}))
    assert "The agent reported no findings." in text


def test_findings_view_score_only_when_done():
    finding = {"requirement": "UC1.1", "packets": [1, 2], "note": "bad", "rule_id": "r1", "rule_version": 2}
    score = [{"requirement": "UC1.1", "planted": 1, "detected": 1, "false_alarms": 0, "precision": 1, "recall": 1}]
    done = {"status": "done", "findings": [finding], "summary": "All set.", "score": score}
    text = text_of(agent.findings_view(done))
    assert "bad" in text and "All set." in text and "100 %" in text
    failed = {"status": "failed", "findings": [], "summary": None, "score": score}
    assert "100 %" not in text_of(agent.findings_view(failed))
    assert "no findings" not in text_of(agent.findings_view(failed))


def test_proposed_view_buttons():
    run = {"proposed": [{"rule_id": "r1", "version": 1, "status": "draft", "kind": "field"}]}
    text = text_of(agent.proposed_view(run))
    assert "r1" in text and "field" in text and "draft" in text
    assert '"type": "agent-rule-action"' in text
    assert '"action": "review"' in text and '"action": "approve"' in text


def test_start_conflict_becomes_alert():
    client = FakeClient(start_agent=ApiError(409, "Another agent run is in progress."))
    run_id, alert = agent.start(client, 3, "UC1.1", "m", False)
    assert run_id is None and "Another agent run is in progress." in text_of(alert)


def test_start_passes_arguments():
    client = FakeClient(start_agent={"id": 9})
    assert agent.start(client, 3, "UC1.1", "m", True) == (9, None)
    assert client.calls == [("start_agent", (3, "UC1.1", "m", True))]


def test_start_needs_choices():
    run_id, alert = agent.start(FakeClient(), None, "UC1.1", "m", False)
    assert run_id is None and "Choose a capture" in text_of(alert)


def test_rule_action_calls_client():
    client = FakeClient(review={}, approve={})
    assert agent.rule_action(client, "review", "r1", 1) is None
    assert agent.rule_action(client, "approve", "r1", 1) is None
    assert client.calls == [("review", ("r1", 1)), ("approve", ("r1", 1))]
    failing = FakeClient(approve=ApiError(409, "not reviewed"))
    assert "not reviewed" in text_of(agent.rule_action(failing, "approve", "r1", 1))


def test_status_line_while_stopping():
    running = {"status": "running", "created": "2026-11-16 12:00:00", "steps": []}
    assert agent.status_line(running, NOW, stopping=True) == "Stopping… (takes effect after the current step)"
    stopped = {"status": "stopped", "error": "stopped by the user"}
    assert agent.status_line(stopped, stopping=True) == "Stopped: stopped by the user"


def test_stop_run_marks_the_run_stopping():
    client = FakeClient(stop_agent={"stopping": True})
    assert agent.stop_run(client, 9) == (9, None)
    assert client.calls == [("stop_agent", (9,))]


def test_stop_run_errors_become_alerts():
    stopping, alert = agent.stop_run(FakeClient(stop_agent=ApiError(409, "Agent run 9 isn't running.")), 9)
    assert stopping is agent.no_update and "isn't running" in text_of(alert)
    stopping, alert = agent.stop_run(FakeClient(), None)
    assert stopping is agent.no_update and agent.NO_RUN in text_of(alert)


def test_render_run_shows_stopping_for_the_stopped_run():
    run = {"status": "running", "created": "2026-11-16 12:00:00", "steps": [], "proposed": [], "findings": None}
    views, running = agent.render_run(FakeClient(agent_run=run), 9, NOW, stopping=9)
    assert running and "Stopping" in text_of(views[0])
    views, _ = agent.render_run(FakeClient(agent_run=run), 9, NOW, stopping=8)
    assert "Stopping" not in text_of(views[0])
