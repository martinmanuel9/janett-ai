"""Live wiring proof against a local Ollama server. Run with `uv run pytest -m live -s`."""

import os

import httpx
import pytest

from janett_ai.core.agent.loop import run_agent
from janett_ai.core.agent.tools import AgentContext
from janett_ai.core.capture import read_pcap
from janett_ai.core.generate import Scenario, generate
from janett_ai.core.records import capture_records
from janett_ai.core.requirements import load_requirements
from janett_ai.core.score import score_findings
from janett_ai.core.skills import load_builtin_skills
from janett_ai.core.store import Store
from janett_ai.llm import OllamaChat

HOST = os.environ.get("JANETT_OLLAMA_HOST", "http://localhost:11434")
MODEL = "ornith-1.5:9b"


def _has_model() -> bool:
    try:
        tags = httpx.get(f"{HOST}/api/tags", timeout=3).json()
    except (httpx.HTTPError, ValueError):
        return False
    return any(m.get("name") == MODEL for m in tags.get("models", []))


pytestmark = pytest.mark.live


@pytest.fixture
def ornith():
    """Skips the test unless Ollama lists the model. The probe runs only when a live test runs."""
    if not _has_model():
        pytest.skip(f"Ollama at {HOST} doesn't list {MODEL}")


def test_agent_finishes_on_ornith_9b(tmp_path, ornith):
    skill = next(s for s in load_builtin_skills() if s.name == "header-identification")
    req = next(r for r in load_requirements() if r.id == "UC1.4")
    pcap, planted = generate(Scenario(faults=["bad_length"]))
    records, non_dis = capture_records(read_pcap(pcap))
    store = Store(tmp_path / "live.db")
    try:
        ctx = AgentContext(store=store, capture_id=1, records=records, non_dis=non_dis, requirement=req, skill=skill)
        steps: list[tuple[str, dict]] = []
        result = run_agent(OllamaChat(MODEL, HOST), ctx, lambda kind, content: steps.append((kind, content)))
    finally:
        store.close()

    print(f"\nstatus: {result.status}\nerror: {result.error}\nsummary: {result.summary}")
    for f in result.findings:
        print(f"finding: {f}")
    print(f"score: {score_findings(result.findings, planted)}")
    print(f"steps: {[kind for kind, _ in steps]}")

    assert result.status in ("done", "stopped")
    assert "failed" not in (result.error or "")
    assert any(kind == "tool" for kind, _ in steps)
