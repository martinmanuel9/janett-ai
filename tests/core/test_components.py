import pytest
from psycopg.types.json import Jsonb

from janett_ai.core.agent.components import COMPONENT_LABELS, COMPONENTS, component_for
from janett_ai.core.db.backfill import backfill_step_components


def test_labels_cover_every_component():
    assert set(COMPONENT_LABELS) == set(COMPONENTS)
    assert COMPONENT_LABELS["bau"] == "Behavioral Analysis Unit (BAU)"


@pytest.mark.parametrize(
    ("kind", "content", "expected"),
    [
        *[
            ("tool", {"name": n}, "monitoring")
            for n in (
                "list_requirements",
                "capture_summary",
                "query_packets",
                "list_packets",
                "get_packet",
                "field_stats",
            )
        ],
        *[("tool", {"name": n}, "rag") for n in ("search_spec", "search_requirements")],
        ("tool", {"name": "propose_rule"}, "planning"),
        *[("tool", {"name": n}, "execution") for n in ("trial_run", "finish")],
        ("tool", {"name": "unknown_tool"}, "planning"),
        ("policy_check", {}, "policies"),
        ("observation", {}, "bau"),
        ("model", {}, "planning"),
        ("decision", {}, "planning"),
        ("error", {}, "planning"),
        *[(k, {"component": "rag"}, "rag") for k in ("component_start", "component_end", "component_error")],
        ("evidence", {}, "rag"),
        ("expectation", {}, "bau"),
        ("round", {}, "planning"),
        # Malformed rows fall back to Planning, so the startup backfill never aborts.
        ("component_start", {}, "planning"),
        ("component_end", {"component": "nowhere"}, "planning"),
        ("component_error", {"component": ["rag"]}, "planning"),
        ("component_start", ["not", "a", "dict"], "planning"),
        ("tool", {"name": ["trial_run"]}, "planning"),
        ("tool", None, "planning"),
    ],
)
def test_component_for(kind, content, expected):
    assert component_for(kind, content, "controller") == expected


def test_store_derives_and_keeps_components(store):
    run_id = store.add_agent_run(
        store.add_capture("c.pcap", b"x", None), "UC1.4", "header-identification", 1, "fake:m", False
    )
    store.add_agent_step(run_id, "tool", {"name": "search_spec"})
    store.add_agent_step(run_id, "model", {}, component="monitoring")
    assert [s["component"] for s in store.agent_run(run_id)["steps"]] == ["rag", "monitoring"]


def test_backfill_fills_old_steps(store):
    run_id = store.add_agent_run(
        store.add_capture("c.pcap", b"x", None), "UC1.4", "header-identification", 1, "fake:m", False
    )
    old = [("tool", {"name": "trial_run"}), ("observation", {}), ("model", {}), ("component_start", {})]
    with store._tx() as conn:
        for step, (kind, content) in enumerate(old, 1):
            conn.execute(
                "INSERT INTO agent_steps (run_id, step, kind, content) VALUES (%s, %s, %s, %s)",
                (run_id, step, kind, Jsonb(content)),
            )
        assert backfill_step_components(conn) == 4
    assert [s["component"] for s in store.agent_run(run_id)["steps"]] == ["execution", "bau", "planning", "planning"]
    with store._tx() as conn:
        assert backfill_step_components(conn) == 0
