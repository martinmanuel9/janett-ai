"""A small HTTP client for the Janett AI API. The UI uses it for every read and write."""

from urllib.parse import quote

import httpx


class ApiError(Exception):
    """The API refused a request or could not be reached. `status` is 0 when there was no response."""

    def __init__(self, status: int, message: str):
        super().__init__(f"{status}: {message}")
        self.status = status
        self.message = message


def _message(response: httpx.Response) -> str:
    """Pulls the human-readable text out of an error body."""
    try:
        body = response.json()
    except ValueError:
        return response.text or f"HTTP {response.status_code}"
    if not isinstance(body, dict):
        return str(body)
    if "errors" in body:  # a failed rule draft
        return "; ".join(map(str, body["errors"]))
    detail = body.get("detail", body)
    if isinstance(detail, list):  # a validation error
        return "; ".join(str(d.get("msg", d)) if isinstance(d, dict) else str(d) for d in detail)
    return str(detail)


class ApiClient:
    """Calls the API. The 300-second default timeout outlasts an LLM draft or explanation."""

    def __init__(
        self, base_url: str, api_key: str, transport: httpx.BaseTransport | None = None, timeout: float = 300.0
    ):
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"), headers={"X-API-Key": api_key}, transport=transport, timeout=timeout
        )

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise ApiError(0, f"could not reach the API: {exc}") from exc
        if response.is_error:
            raise ApiError(response.status_code, _message(response))
        return response

    def get_error(self, path: str) -> str:
        """Returns the message of the error that a GET of `path` raises. Used by tests."""
        try:
            self._request("GET", path)
        except ApiError as exc:
            return exc.message
        raise AssertionError("expected an error")

    def requirements(self) -> list[dict]:
        return self._request("GET", "/requirements").json()

    def captures(self) -> list[dict]:
        return self._request("GET", "/captures").json()

    def upload(self, name: str, data: bytes, protocol: str = "dis") -> dict:
        """Uploads a capture of `protocol`, "dis" or "ipv6". An IPv6 upload may be a notebook-format CSV."""
        return self._request("POST", "/captures", files={"file": (name, data)}, data={"protocol": protocol}).json()

    def generate(self, faults: list[str]) -> dict:
        return self._request("POST", "/captures/generate", json={"faults": faults}).json()

    def hello_world(self, requirement_id: str) -> dict:
        return self._request("POST", f"/captures/hello-world/{requirement_id}").json()

    def run(self, capture_id: int) -> dict:
        return self._request("POST", "/runs", json={"capture_id": capture_id}).json()

    def runs(self) -> list[dict]:
        return self._request("GET", "/runs").json()

    def get_run(self, run_id: int) -> dict:
        return self._request("GET", f"/runs/{run_id}").json()

    def export(self, run_id: int, fmt: str) -> str:
        return self._request("GET", f"/runs/{run_id}/export.{fmt}").text

    def explain(self, run_id: int, rule_id: str) -> str:
        return self._request("POST", f"/runs/{run_id}/verdicts/{rule_id}/explain").json()["explanation"]

    def rules(self) -> list[dict]:
        return self._request("GET", "/rules").json()

    def draft(self, requirement_id: str) -> list[dict]:
        return self._request("POST", f"/requirements/{requirement_id}/draft").json()

    def review(self, rule_id: str, version: int) -> dict:
        return self._request("POST", f"/rules/{rule_id}/{version}/review").json()

    def approve(self, rule_id: str, version: int) -> dict:
        return self._request("POST", f"/rules/{rule_id}/{version}/approve").json()

    def retire(self, rule_id: str, version: int) -> dict:
        return self._request("POST", f"/rules/{rule_id}/{version}/retire").json()

    def packets(self, capture_id: int) -> dict:
        return self._request("GET", f"/captures/{capture_id}/packets").json()

    def packet(self, capture_id: int, index: int) -> dict:
        """Returns one packet as protocol sections, for the packet inspector."""
        return self._request("GET", f"/captures/{capture_id}/packets/{index}").json()

    def spec_page(self, corpus: str, page: int | str) -> dict:
        """Returns one spec page or RFC section as `{corpus, page, label, text}`, for the citation panel."""
        return self._request("GET", f"/spec/{corpus}/pages/{quote(str(page), safe='')}").json()

    def submit_review(self, capture_id: int, seconds: int, verdicts: list[dict]) -> dict:
        body = {"seconds": seconds, "verdicts": verdicts}
        return self._request("POST", f"/captures/{capture_id}/manual-reviews", json=body).json()

    def manual_review(self, review_id: int) -> dict:
        return self._request("GET", f"/manual-reviews/{review_id}").json()

    def manual_reviews(self, capture_id: int) -> list[dict]:
        return self._request("GET", f"/captures/{capture_id}/manual-reviews").json()

    def compare(self, capture_id: int) -> dict:
        return self._request("GET", f"/captures/{capture_id}/compare").json()

    def models(self) -> list[dict]:
        return self._request("GET", "/models").json()

    def start_agent(
        self,
        capture_id: int,
        requirement_id: str,
        model: str,
        think: bool,
        observer_budget: int = 8,
        rounds: int = 1,
        critic: str = "auto",
    ) -> dict:
        """Starts an agent run. `critic` is "auto", "none", or a model ID."""
        body = {
            "capture_id": capture_id,
            "requirement_id": requirement_id,
            "model": model,
            "think": think,
            "observer_budget": observer_budget,
            "rounds": rounds,
            "critic": critic,
        }
        return self._request("POST", "/agent-runs", json=body).json()

    def agent_run(self, run_id: int) -> dict:
        return self._request("GET", f"/agent-runs/{run_id}").json()

    def agent_runs(self, capture_id: int | None = None, limit: int | None = None) -> list[dict]:
        """Lists agent runs without their steps, newest first: one capture's runs, or every run.

        `limit` keeps the newest runs of every capture; it doesn't apply to one capture's runs.
        """
        if capture_id is not None:
            return self._request("GET", f"/captures/{capture_id}/agent-runs").json()
        params = {} if limit is None else {"limit": limit}
        return self._request("GET", "/agent-runs", params=params).json()

    def stop_agent(self, run_id: int) -> dict:
        return self._request("POST", f"/agent-runs/{run_id}/stop").json()

    def skills(self) -> list[dict]:
        return self._request("GET", "/skills").json()

    def skill(self, name: str, version: int) -> dict:
        return self._request("GET", f"/skills/{name}/{version}").json()

    def save_skill(self, name: str, text: str) -> dict:
        return self._request("POST", f"/skills/{name}", json={"text": text}).json()

    def skill_action(self, action: str, name: str, version: int) -> dict:
        """Moves a skill version along its lifecycle. `action` is `review`, `approve`, or `retire`."""
        return self._request("POST", f"/skills/{name}/{version}/{action}").json()

    def standard_requirements(
        self, q: str = "", level: str | None = None, status: str | None = None, limit: int = 50, offset: int = 0
    ) -> dict:
        """Returns `{total, ranked, rows}`. With `q`, `ranked` is true and `total` is a lower bound over the best matches."""
        params = {"q": q, "limit": limit, "offset": offset}
        if level:
            params["level"] = level
        if status:
            params["status"] = status
        return self._request("GET", "/standard-requirements", params=params).json()

    def related_requirements(self, requirement_id: str, k: int = 5) -> list[dict]:
        """Returns the standard requirements nearest to one of Janett's requirements, closest first."""
        return self._request("GET", f"/requirements/{quote(requirement_id, safe='')}/related", params={"k": k}).json()

    def passages(self, corpus: str, q: str = "", k: int = 10) -> list[dict]:
        """Returns up to `k` passages of the corpus, "dis" or "ipv6", that match `q`."""
        return self._request("GET", "/passages", params={"corpus": corpus, "q": q, "k": k}).json()
