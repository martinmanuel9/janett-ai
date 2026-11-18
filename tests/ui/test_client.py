import json

import httpx
import pytest

from janett_ai.ui.client import ApiClient, ApiError


def make_client(handler) -> ApiClient:
    return ApiClient("http://api", "k", transport=httpx.MockTransport(handler))


def test_client_sends_key():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("X-API-Key"))
        return httpx.Response(200, json=[])

    client = make_client(handler)
    client.captures()
    client.rules()
    client.requirements()
    client.upload("a.pcap", b"x")
    assert seen == ["k"] * 4


def test_client_error():
    client = make_client(lambda r: httpx.Response(409, json={"detail": "no manifest"}))
    with pytest.raises(ApiError) as exc:
        client.run(1)
    assert exc.value.status == 409
    assert "no manifest" in exc.value.message


def test_client_error_shapes():
    def handler(request):
        if request.url.path == "/a":
            return httpx.Response(502, json={"errors": ["bad json", "bad kind"], "raw": "x"})
        if request.url.path == "/b":
            return httpx.Response(422, json={"detail": [{"msg": "too small"}]})
        return httpx.Response(500, text="boom")

    client = make_client(handler)
    assert "bad json" in client.get_error("/a")
    assert "too small" in client.get_error("/b")
    assert client.get_error("/c")


def test_client_network_error_becomes_api_error():
    def handler(request):
        raise httpx.ConnectError("down")

    with pytest.raises(ApiError) as exc:
        make_client(handler).captures()
    assert exc.value.status == 0


def test_client_default_timeout_outlasts_llm_calls():
    client = ApiClient("http://api", "k")
    assert client._http.timeout.read == 300


def test_compose_gives_gunicorn_room_for_llm_calls():
    import re
    from pathlib import Path

    text = (Path(__file__).parents[2] / "compose.yaml").read_text()
    (line,) = re.findall(r'command: (\["gunicorn".*\])', text)
    command = json.loads(line)
    assert command[command.index("--timeout") + 1] == "300"
    assert command[command.index("--threads") + 1] == "4"


def test_manual_review_client_paths():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, request.content))
        return httpx.Response(
            200, json=[] if request.url.path.endswith("manual-reviews") and request.method == "GET" else {}
        )

    client = make_client(handler)
    client.packets(3)
    client.submit_review(
        3, 42, [{"requirement": "UC1.1", "packets": [1], "verdict": "pass", "reason": "", "field": None}]
    )
    client.manual_review(9)
    client.manual_reviews(3)
    assert [(m, p) for m, p, _ in seen] == [
        ("GET", "/captures/3/packets"),
        ("POST", "/captures/3/manual-reviews"),
        ("GET", "/manual-reviews/9"),
        ("GET", "/captures/3/manual-reviews"),
    ]
    assert json.loads(seen[1][2]) == {
        "seconds": 42,
        "verdicts": [{"requirement": "UC1.1", "packets": [1], "verdict": "pass", "reason": "", "field": None}],
    }


def test_agent_client_paths():
    seen, queries = [], []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, request.content))
        queries.append(request.url.query)
        return httpx.Response(200, json={})

    client = make_client(handler)
    client.models()
    client.start_agent(3, "UC1.1", "m", True)
    client.agent_run(5)
    client.agent_runs(3)
    client.agent_runs()
    client.agent_runs(limit=5)
    client.stop_agent(5)
    assert [(m, p) for m, p, _ in seen] == [
        ("GET", "/models"),
        ("POST", "/agent-runs"),
        ("GET", "/agent-runs/5"),
        ("GET", "/captures/3/agent-runs"),
        ("GET", "/agent-runs"),
        ("GET", "/agent-runs"),
        ("POST", "/agent-runs/5/stop"),
    ]
    assert queries[4:6] == [b"", b"limit=5"]
    assert json.loads(seen[1][2]) == {
        "capture_id": 3,
        "requirement_id": "UC1.1",
        "model": "m",
        "think": True,
        "observer_budget": 8,
        "critic": "auto",
    }


def test_start_agent_sends_run_settings():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={})

    make_client(handler).start_agent(3, "UC1.1", "m", False, observer_budget=5, critic="none")
    assert seen[0] == {**seen[0], "observer_budget": 5, "critic": "none"}
    assert "rounds" not in seen[0]  # rounds are automatic (D49)


def test_skill_paths():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, request.content))
        return httpx.Response(200, json={})

    client = make_client(handler)
    client.skills()
    client.skill("s", 2)
    client.save_skill("s", "text")
    client.skill_action("approve", "s", 2)
    assert [(m, p) for m, p, _ in seen] == [
        ("GET", "/skills"),
        ("GET", "/skills/s/2"),
        ("POST", "/skills/s"),
        ("POST", "/skills/s/2/approve"),
    ]
    assert json.loads(seen[2][2]) == {"text": "text"}


def test_compare_gets_the_capture_comparison():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path))
        return httpx.Response(200, json={"capture_id": 3, "has_ground_truth": True, "rows": []})

    data = ApiClient("http://api", "k", transport=httpx.MockTransport(handler)).compare(3)
    assert seen == [("GET", "/captures/3/compare")] and data["capture_id"] == 3


def test_client_hello_world():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        return httpx.Response(200, json={"id": 3})

    assert make_client(handler).hello_world("UC1.4") == {"id": 3}
    assert seen == [("POST", "/captures/hello-world/UC1.4")]


def test_client_standard_requirements_sends_filters():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.url.params))
        return httpx.Response(200, json={"total": 0, "ranked": False, "rows": []})

    client = make_client(handler)
    client.standard_requirements()
    client.standard_requirements("tag", "shall", "approved", 20, 40)
    assert seen == [
        {"q": "", "limit": "50", "offset": "0"},
        {"q": "tag", "level": "shall", "status": "approved", "limit": "20", "offset": "40"},
    ]


def test_client_related_and_passages():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, dict(request.url.params)))
        return httpx.Response(200, json=[])

    client = make_client(handler)
    assert client.related_requirements("UC1.4") == [] and client.passages("dis", "tag", 3) == []
    assert seen == [("/requirements/UC1.4/related", {"k": "5"}), ("/passages", {"corpus": "dis", "q": "tag", "k": "3"})]
