from datetime import UTC, datetime

from janett_ai.ui import agent
from janett_ai.ui.client import ApiError
from tests.ui.test_callbacks import FakeClient, text_of

NOW = datetime(2026, 11, 16, 12, 0, 37, tzinfo=UTC)


def model_step(n, text="", thinking="", calls=()):
    return {"step": n, "kind": "model", "content": {"text": text, "thinking": thinking, "tool_calls": list(calls)}}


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


def test_status_line_during_a_rerun_observer_round():
    created = "2026-11-16 12:00:00"
    first = [model_step(1), model_step(2)]
    rerun = {"step": 3, "kind": "round", "round": 2, "role": "controller", "content": {"action": "rerun_observer"}}
    observing = {"step": 4, "kind": "observation", "round": 2, "role": "observer", "content": {}}
    running = {"status": "running", "created": created, "steps": [*first, rerun, observing]}
    assert agent.status_line(running, NOW) == "Running: round 2, BAU reviews the disputed packets again · 37 s"
    revise = {**rerun, "content": {"action": "revise_rule"}}
    running = {"status": "running", "created": created, "steps": [*first, revise, {**model_step(5), "round": 2}]}
    assert agent.status_line(running, NOW) == "Running: step 1 of 15 · 37 s"


def test_start_conflict_becomes_alert():
    client = FakeClient(start_agent=ApiError(409, "Another agent run is in progress."))
    run_id, alert = agent.start(client, 3, "UC1.1", "m", False)
    assert run_id is None and "Another agent run is in progress." in text_of(alert)


def test_start_passes_arguments():
    client = FakeClient(start_agent={"id": 9})
    assert agent.start(client, 3, "UC1.1", "m", True) == (9, None)
    assert client.calls == [("start_agent", (3, "UC1.1", "m", True), {"observer_budget": 8, "critic": "auto"})]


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
