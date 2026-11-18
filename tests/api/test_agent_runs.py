"""Agent runs with the observer, the critic, and controller rounds."""

import time

import pytest
from fastapi.testclient import TestClient

from janett_ai import llm
from janett_ai.api.app import create_app
from janett_ai.core.agent.roles import MAX_ROUNDS
from janett_ai.core.provider import FakeChatProvider, FakeProvider
from janett_ai.core.store import Conflict
from janett_ai.testing import ScriptedChat
from tests.agent_turns import expect, finish, index_invented_spec

KEY = {"X-API-Key": "secret"}
FAKE_MODELS = [{"id": "fake:m", "label": "Fake", "default": True}, {"id": "fake:critic", "label": "Critic"}]


@pytest.fixture
def make(make_store):
    def build(chat_provider, models=FAKE_MODELS):
        store = make_store()
        app = create_app(store, FakeProvider([]), "secret", set(), chat_provider=chat_provider, models=lambda: models)
        client = TestClient(app, headers=KEY)
        client.store = store
        return client

    return build


def _capture(client):
    r = client.post("/captures/generate", json={"faults": ["bad_length"]})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _start(client, capture_id, **over):
    body = {"capture_id": capture_id, "requirement_id": "UC1.4", "model": "fake:m", **over}
    return client.post("/agent-runs", json=body)


def _wait(client, run_id):
    deadline = time.monotonic() + 10
    while True:
        run = client.get(f"/agent-runs/{run_id}").json()
        if run["status"] != "running" or time.monotonic() > deadline:
            return run
        time.sleep(0.02)


def test_agent_run_settings_round_trip(make):
    built = []

    def chat_provider(model_id):
        built.append(model_id)
        return FakeChatProvider([expect(), finish()])

    client = make(chat_provider)
    r = _start(client, _capture(client), observer_budget=7, critic="fake:critic")
    assert r.status_code == 202, r.text
    run = _wait(client, r.json()["id"])
    assert (run["observer_budget"], run["rounds"], run["critic_model"]) == (7, 3, "fake:critic")
    assert built == ["fake:m", "fake:critic"]
    assert (run["observations"], run["decisions"][0]["action"]) == ([], "stop")
    (listed,) = client.get("/agent-runs").json()
    assert (listed["observer_budget"], listed["rounds"], listed["critic_model"]) == (7, 3, "fake:critic")


def test_agent_run_defaults_and_no_critic(make):
    client = make(lambda _id: FakeChatProvider([expect(), finish()]))
    run = _wait(client, _start(client, _capture(client), critic="none").json()["id"])
    assert (run["observer_budget"], run["rounds"], run["critic_model"]) == (8, MAX_ROUNDS, None)


def test_auto_critic_without_an_available_default_is_none(make):
    client = make(lambda _id: FakeChatProvider([expect(), finish()]))
    run = _wait(client, _start(client, _capture(client)).json()["id"])
    assert run["critic_model"] is None


def test_auto_critic_picks_other_family():
    assert llm.default_critic("ollama:ornith-1.5:35b", {}) == "ollama:ornith-1.5:9b"
    assert llm.default_critic("ollama:ornith-1.5:35b-32k", {}) == "ollama:ornith-1.5:9b"
    assert llm.default_critic("ollama:ornith-1.5:9b", {}) == "ollama:qwen3.6:latest"
    assert llm.default_critic("ollama:qwen3.6:latest", {}) == "ollama:ornith-1.5:35b-32k"
    assert llm.default_critic("anthropic:claude-sonnet-5-5", {"ANTHROPIC_API_KEY": "k"}) == "ollama:ornith-1.5:35b-32k"
    assert llm.default_critic("scripted:demo", {"JANETT_SCRIPTED_MODEL": "1"}) == "scripted:demo"
    assert llm.default_critic("scripted:demo", {}) is None


def test_qwen_is_offered():
    assert {"id": "ollama:qwen3.6:latest", "label": "Qwen 3.6 36B (local)", "default": False} in llm.available_models(
        {}
    )


def test_sent_rounds_are_ignored(make):
    # Rounds are automatic (D49), but older clients still send `rounds`.
    client = make(lambda _id: FakeChatProvider([expect(), finish()]))
    r = _start(client, _capture(client), rounds=1)
    assert r.status_code == 202, r.text
    run = _wait(client, r.json()["id"])
    assert (run["status"], run["rounds"]) == ("done", MAX_ROUNDS)
    assert [d["round"] for d in run["decisions"]] == [1]


def test_settings_out_of_range_are_422(make):
    client = make(lambda _id: FakeChatProvider([expect(), finish()]))
    capture_id = _capture(client)
    assert _start(client, capture_id, observer_budget=-1).status_code == 422
    assert _start(client, capture_id, observer_budget=51).status_code == 422
    r = _start(client, capture_id, critic="nope:x")
    assert (r.status_code, r.json()["detail"]) == (422, "Unknown critic model nope:x.")
    assert client.store.running_agent_run() is None


def test_read_run_has_observations_and_decisions(make, monkeypatch):
    monkeypatch.setenv("JANETT_SCRIPTED_MODEL", "1")
    client = make(lambda _id: ScriptedChat(delay_s=0), models=[{**llm.SCRIPTED_MODEL, "default": True}])
    index_invented_spec(client.store)
    capture_id = _capture(client)
    r = _start(client, capture_id, model="scripted:demo", observer_budget=3)
    assert r.status_code == 202, r.text
    run = _wait(client, r.json()["id"])
    assert run["status"] == "done", run
    assert run["critic_model"] == "scripted:demo"
    (finding,) = run["findings"]
    observations = run["observations"]
    assert len(observations) == 3
    assert {o["assessment"] for o in observations} == {"agree"}
    assert all(c["status"] == "verified" for o in observations for c in o["citations"])
    flagged = [o for o in observations if o["packet"] in finding["packets"]]
    assert flagged and all(o["critique"]["stance"] == "uphold" for o in flagged)
    assert [(d["round"], d["action"], d["final"]) for d in run["decisions"]] == [(1, "accept", True)]
    roles = {(s["kind"], s["role"], s["round"]) for s in run["steps"]}
    assert ("observation", "observer", 1) in roles and ("decision", "controller", 1) in roles
    assert ("model", "controller", 1) in roles


def test_observations_keep_the_latest_per_round_and_packet(make):
    client = make(lambda _id: FakeChatProvider([expect(), finish()]))
    capture_id = _capture(client)
    run_id = client.store.add_agent_run(capture_id, "UC1.4", "header-identification", 1, "fake:m", False)
    base = {"rule_id": "R", "rule_version": 1, "outcome": "fail", "explanation": "", "citations": [], "fields": []}
    for round_, packet, assessment in [(1, 4, "agree"), (1, 4, "dispute"), (2, 4, "agree"), (1, 9, "agree")]:
        obs = {**base, "round": round_, "packet": packet, "assessment": assessment}
        client.store.add_agent_step(run_id, "observation", obs, role="observer", round=round_)
    client.store.finish_agent_run(run_id, "done", [], "", None, 1)
    run = client.get(f"/agent-runs/{run_id}").json()
    assert [(o["round"], o["packet"], o["assessment"]) for o in run["observations"]] == [
        (1, 4, "dispute"),
        (1, 9, "agree"),
        (2, 4, "agree"),
    ]
    assert run["decisions"] == []


def test_start_maps_a_conflict_from_the_store_to_409(make, monkeypatch):
    client = make(lambda _id: FakeChatProvider([expect(), finish()]))
    capture_id = _capture(client)

    def lose_the_race(*_args, **_kwargs):
        raise Conflict("an agent run is already running")

    monkeypatch.setattr(client.store, "add_agent_run", lose_the_race)
    r = _start(client, capture_id)
    assert r.status_code == 409, r.text
    assert "already running" in r.json()["detail"]


def test_run_records_effective_tools(make):
    client = make(lambda _id: FakeChatProvider([expect(), finish()]))
    run = _wait(client, _start(client, _capture(client)).json()["id"])
    assert isinstance(run["tools"], list) and run["tools"][-1] == "search_requirements"
    assert run["tools"][:-1] == client.store.approved_skill_for("UC1.4")[0].tools
    assert client.get(f"/agent-runs/{run['id']}").json()["tools"] == run["tools"]
    (listed,) = client.get("/agent-runs").json()
    assert isinstance(listed["tools"], list) and listed["tools"] == run["tools"]


def test_ipv6_run_records_tools_without_the_dis_platform_tool(make):
    client = make(lambda _id: FakeChatProvider([expect(), finish()]))
    capture_id = client.post("/captures/hello-world/IP6.2").json()["id"]
    r = _start(client, capture_id, requirement_id="IP6.2")
    assert r.status_code == 202, r.text
    run = _wait(client, r.json()["id"])
    assert run["tools"] == client.store.approved_skill_for("IP6.2")[0].tools
    assert "search_requirements" not in run["tools"]


def test_api_steps_have_component(make):
    client = make(lambda _id: FakeChatProvider([expect(), finish()]))
    capture_id = _capture(client)
    run_id = client.store.add_agent_run(capture_id, "UC1.4", "header-identification", 1, "fake:m", False)
    client.store.add_agent_step(run_id, "tool", {"name": "search_spec", "arguments": {}, "result": {}})
    client.store.add_agent_step(run_id, "policy_check", {"rule_id": None, "passed": False, "problems": ["x"]})
    client.store.finish_agent_run(run_id, "done", [], "", None, 1)
    steps = client.get(f"/agent-runs/{run_id}").json()["steps"]
    assert [s["component"] for s in steps] == ["rag", "policies"]
