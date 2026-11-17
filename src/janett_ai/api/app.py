"""The HTTP API. The only layer that touches storage and the LLM."""

import csv
import io
import logging
import secrets
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from janett_ai import llm
from janett_ai.core.agent.loop import AgentResult, run_agent
from janett_ai.core.agent.tools import AgentContext
from janett_ai.core.capture import DEFAULT_DIS_PORTS, PcapError, read_pcap
from janett_ai.core.drafting import DraftError, critique, draft_rules, explain
from janett_ai.core.generate import Scenario, generate, hello_world
from janett_ai.core.provider import ChatProvider, Provider, ProviderError
from janett_ai.core.records import capture_records
from janett_ai.core.requirements import Requirement, load_requirements
from janett_ai.core.rules.evaluate import evaluate
from janett_ai.core.rules.model import Rule, RuleDraft
from janett_ai.core.score import Finding, score, score_findings
from janett_ai.core.skills import parse_skill
from janett_ai.core.spec import index_pdf, search, spec_indexed
from janett_ai.core.store import Conflict, Store

_log = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
_EXCERPTS = 5
_EXPLAIN_RECORDS = 5
MAX_PACKET_ROWS = 5000
_EXPORT_COLUMNS = [
    "rule_id",
    "version",
    "cites",
    "outcome",
    "checked",
    "failed",
    "packets",
    "detail",
    "explanation",
]


class RunRequest(BaseModel):
    capture_id: int


class SkillRequest(BaseModel):
    text: str


class AgentRunRequest(BaseModel):
    capture_id: int
    requirement_id: str
    model: str
    think: bool = False


class ManualReviewRequest(BaseModel):
    seconds: int = Field(ge=0)
    flags: list[Finding]


SCORE_FIELDS = ("planted", "detected", "false_alarms", "precision", "recall")


def create_app(
    store: Store,
    provider: Provider,
    api_key: str,
    manifest: set[str],
    dis_ports: frozenset[int] = DEFAULT_DIS_PORTS,
    spec_pdf: Path | None = None,
    chat_provider: Callable[[str], ChatProvider] = llm.chat_provider,
    models: Callable[[], list[dict]] = llm.available_models,
) -> FastAPI:
    """Builds the API over `store` and `provider`.

    `manifest` holds the requirement IDs that JANETT already covers. `dis_ports`
    holds the UDP ports that carry DIS; other datagrams are left out of runs.
    When `spec_pdf` is set, the app indexes it in a background thread at
    startup and serves requests at once; `/health` reports `spec_indexed:
    false` until indexing finishes.

    `chat_provider` builds the agent's chat model from a model ID, and `models`
    lists the model IDs that agent runs accept. At most one agent run is
    running at a time; runs left running by an earlier process are marked failed.
    """
    indexing = threading.Event()  # set while the background index runs
    agent_lock = threading.Lock()  # makes the running check and the insert of a new run atomic
    stop_events: dict[int, threading.Event] = {}  # one per running agent run
    store.fail_running_agent_runs("interrupted by a restart")

    def index_spec(path: Path) -> None:
        try:
            index_pdf(store, path)
        except Exception:  # noqa: BLE001 - a bad PDF must not stop the app
            _log.exception("could not index %s; running without the spec", path)
        finally:
            indexing.clear()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if spec_pdf is not None:
            indexing.set()
            threading.Thread(target=index_spec, args=(spec_pdf,), name="spec-index", daemon=True).start()
        yield

    def require_key(x_api_key: str | None = Header(default=None)) -> None:
        if x_api_key is None or not secrets.compare_digest(x_api_key.encode(), api_key.encode()):
            raise HTTPException(401, "missing or invalid X-API-Key")

    app = FastAPI(
        title="janett-ai",
        dependencies=[Depends(require_key)],
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    requirements = {r.id: r for r in load_requirements()}

    def requirement(req_id: str) -> Requirement:
        if req_id not in requirements:
            raise HTTPException(404, f"no requirement {req_id}")
        return requirements[req_id]

    def get_capture(capture_id: int):
        try:
            return store.capture(capture_id)
        except KeyError:
            raise HTTPException(404, f"no capture {capture_id}") from None

    def get_planted(capture_id: int):
        """Returns the capture's planted faults without loading its pcap bytes."""
        try:
            return store.planted(capture_id)
        except KeyError:
            raise HTTPException(404, f"no capture {capture_id}") from None

    def get_run(run_id: int) -> dict:
        try:
            return store.run(run_id)
        except KeyError:
            raise HTTPException(404, f"no run {run_id}") from None

    def rule_view(rule: Rule) -> dict:
        return {**rule.model_dump(mode="json"), "critiques": store.critiques(rule.id, rule.version)}

    def run_view(run: dict) -> dict:
        verdicts = [
            {**v.model_dump(mode="json"), "explanation": store.explanation(run["id"], v.rule_id)}
            for v in run["verdicts"]
        ]
        view = {**run, "verdicts": verdicts}
        planted = get_planted(run["capture_id"])
        if planted is not None:
            named = {(v.rule_id, v.rule_version) for v in run["verdicts"]}
            rules = [r for r in store.rules() if (r.id, r.version) in named]
            view["score"] = [s.model_dump() for s in score(run["verdicts"], rules, planted)]
        return view

    def export_rows(run_id: int) -> list[dict]:
        run = run_view(get_run(run_id))
        cites = {(r.id, r.version): r.cites for r in store.rules()}
        return [
            {
                "rule_id": v["rule_id"],
                "version": v["rule_version"],
                "cites": cites.get((v["rule_id"], v["rule_version"]), []),
                "outcome": v["outcome"],
                "checked": v["checked"],
                "failed": v["failed"],
                "packets": v["packets"],
                "detail": v["detail"],
                "explanation": v["explanation"],
            }
            for v in run["verdicts"]
        ]

    def records_of(pcap: bytes) -> tuple[list[dict], int]:
        return capture_records(read_pcap(pcap), dis_ports)

    def stored_capture(name: str, pcap: bytes, planted) -> dict:
        capture = read_pcap(pcap)
        records, non_dis = capture_records(capture, dis_ports)
        capture_id = store.add_capture(name, pcap, planted)
        return {
            "id": capture_id,
            "datagrams": len(records),
            "skipped_frames": capture.skipped_frames,
            "non_dis": non_dis,
        }

    @app.get("/health")
    def health() -> dict:
        """Reports liveness, whether the spec PDF is indexed, and the LLM in use."""
        indexed = not indexing.is_set() and spec_indexed(store)
        return {"ok": True, "spec_indexed": indexed, "llm": provider.name}

    @app.get("/requirements")
    def list_requirements() -> list[dict]:
        """Lists requirements with `covered_by_janett` and the IDs of their approved rules."""
        approved = store.approved_rules()
        return [
            {
                **r.model_dump(),
                "covered_by_janett": r.id in manifest,
                "approved_rules": [rule.id for rule in approved if r.id in rule.cites],
            }
            for r in requirements.values()
        ]

    @app.post("/captures")
    def upload_capture(file: UploadFile) -> dict:
        """Stores an uploaded classic pcap and returns `{id, datagrams, skipped_frames, non_dis}`.

        `datagrams` counts DIS datagrams. `non_dis` counts UDP datagrams on other ports.
        """
        data = file.file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, f"upload exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
        try:
            return stored_capture(file.filename or "upload.pcap", data, None)
        except PcapError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/captures/generate")
    def generate_capture(scenario: Scenario) -> dict:
        """Generates a demo capture with planted faults and returns its summary plus `planted`."""
        pcap, planted = generate(scenario)
        name = f"generated-seed{scenario.seed}" + "".join(f"-{f}" for f in scenario.faults)
        return {**stored_capture(name, pcap, planted), "planted": [p.model_dump() for p in planted]}

    @app.post("/captures/hello-world/{requirement_id}")
    def hello_world_capture(requirement_id: str) -> dict:
        """Generates the smallest capture that plants one requirement's fault, like `POST /captures/generate`."""
        req = requirement(requirement_id)
        if req.hello_world is None:
            raise HTTPException(422, f"{req.id} has no hello world yet.")
        _, pcap, planted = hello_world(req.id)
        name = f"Hello world: {req.id} {req.title}"
        return {**stored_capture(name, pcap, planted), "planted": [p.model_dump() for p in planted]}

    @app.get("/captures")
    def list_captures() -> list[dict]:
        """Lists captures as `{id, name, created, size, has_planted}`."""
        return store.captures()

    @app.get("/captures/{capture_id}/pcap")
    def download_capture(capture_id: int) -> Response:
        """Downloads the stored pcap bytes."""
        name, pcap, _ = get_capture(capture_id)
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in name)
        return Response(
            pcap,
            media_type="application/vnd.tcpdump.pcap",
            headers={"Content-Disposition": f'attachment; filename="{safe}"'},
        )

    @app.get("/captures/{capture_id}/packets")
    def list_packets(capture_id: int) -> dict:
        """Lists the capture's DIS records in order, capped at 5000, with `non_dis` and `truncated`."""
        _, pcap, _ = get_capture(capture_id)
        records, non_dis = records_of(pcap)
        return {"rows": records[:MAX_PACKET_ROWS], "non_dis": non_dis, "truncated": len(records) > MAX_PACKET_ROWS}

    def review_view(review: dict) -> dict:
        planted = get_planted(review["capture_id"])
        scored = score_findings(review["flags"], planted)
        return {
            **review,
            "flags": [f.model_dump() for f in review["flags"]],
            "score": None if scored is None else [s.model_dump() for s in scored],
        }

    @app.post("/captures/{capture_id}/manual-reviews")
    def create_manual_review(capture_id: int, body: ManualReviewRequest) -> dict:
        """Stores a manual review; returns it with a `score`, or null without planted faults.

        Returns 422 for a flag that names an unknown requirement or a packet index
        that isn't a DIS record of the capture.
        """
        _, pcap, _ = get_capture(capture_id)
        indexes = {r["index"] for r in records_of(pcap)[0]}
        for flag in body.flags:
            if flag.requirement not in requirements:
                raise HTTPException(422, f"no requirement {flag.requirement}")
            unknown = [p for p in flag.packets if p not in indexes]
            if unknown:
                raise HTTPException(422, f"no DIS packet with index {unknown[0]} in capture {capture_id}")
        return review_view(store.manual_review(store.add_manual_review(capture_id, body.seconds, body.flags)))

    @app.get("/captures/{capture_id}/manual-reviews")
    def list_manual_reviews(capture_id: int) -> list[dict]:
        """Lists the capture's manual reviews, newest first."""
        get_planted(capture_id)
        return store.manual_reviews(capture_id)

    @app.get("/manual-reviews/{review_id}")
    def read_manual_review(review_id: int) -> dict:
        """Returns a manual review with its flags and a `score`, or null without planted faults."""
        try:
            review = store.manual_review(review_id)
        except KeyError:
            raise HTTPException(404, f"no manual review {review_id}") from None
        return review_view(review)

    @app.get("/captures/{capture_id}/compare")
    def compare(capture_id: int) -> dict:
        """Compares manual review, AI agent, and approved rules, per requirement.

        Each side is null when it has not run. Its score fields are null when the capture has no planted faults.
        """
        planted = get_planted(capture_id)

        def side(rows: list[dict] | None, requirement_id: str, **extra) -> dict:
            row = next((r for r in rows or [] if r["requirement"] == requirement_id), None)
            if planted is None:
                counts = dict.fromkeys(SCORE_FIELDS)
            elif row is None:
                counts = {"planted": 0, "detected": 0, "false_alarms": 0, "precision": None, "recall": None}
            else:
                counts = {k: row[k] for k in SCORE_FIELDS}
            return {**counts, **extra}

        reviews = store.manual_reviews(capture_id)
        manual_rows = None
        if reviews:
            scored = score_findings(store.manual_review(reviews[0]["id"])["flags"], planted)
            manual_rows = [s.model_dump() for s in scored or []]
        capture_runs = [r for r in store.runs() if r["capture_id"] == capture_id]
        rules_view = run_view(store.run(capture_runs[0]["id"])) if capture_runs else None
        agent_done = [r for r in store.agent_runs(capture_id) if r["status"] == "done"]
        rows = []
        for req in requirements.values():
            if req.drafting != "now":
                continue
            ai_run = next((r for r in agent_done if r["requirement_id"] == req.id), None)
            ai = None
            if ai_run is not None:
                found = score_findings([Finding.model_validate(f) for f in ai_run["findings"] or []], planted)
                ai = side(
                    [s.model_dump() for s in found or []],
                    req.id,
                    seconds=ai_run["seconds"],
                    run_id=ai_run["id"],
                    model=ai_run["model"],
                )
            rows.append(
                {
                    "requirement": req.id,
                    "title": req.title,
                    "manual": None
                    if manual_rows is None
                    else side(manual_rows, req.id, seconds=reviews[0]["seconds"], review_id=reviews[0]["id"]),
                    "ai": ai,
                    "rules": None
                    if rules_view is None
                    else side(rules_view.get("score"), req.id, run_id=rules_view["id"]),
                }
            )
        return {"capture_id": capture_id, "has_ground_truth": planted is not None, "rows": rows}

    @app.get("/models")
    def list_models() -> list[dict]:
        """Lists the models that agent runs accept, as `{id, label, default}`."""
        return models()

    def finish_agent(run_id: int, provider: ChatProvider, ctx: AgentContext, think: bool) -> None:
        stop = stop_events[run_id]
        start = time.monotonic()
        result = AgentResult(status="failed", error="the run ended without a result")
        try:
            result = run_agent(
                provider,
                ctx,
                record=lambda kind, content: store.add_agent_step(run_id, kind, content),
                stop_requested=stop.is_set,
                think=think,
            )
        except Exception as exc:  # noqa: BLE001 - any crash must end the run, not leave it running
            _log.exception("agent run %s crashed", run_id)
            result = AgentResult(status="failed", error=str(exc) or type(exc).__name__)
        finally:
            try:
                try:
                    store.finish_agent_run(
                        run_id, result.status, result.findings, result.summary, result.error, time.monotonic() - start
                    )
                except Exception as exc:  # noqa: BLE001 - a run left running would block every later run
                    _log.exception("could not record how agent run %s ended", run_id)
                    store.fail_running_agent_runs(f"couldn't record the run's result: {exc}")
            finally:
                with agent_lock:
                    stop_events.pop(run_id, None)

    @app.post("/agent-runs", status_code=202)
    def create_agent_run(body: AgentRunRequest) -> dict:
        """Starts an agent run in the background and returns `{id}`.

        Returns 404 for an unknown capture or requirement, 422 when no approved
        skill covers the requirement or the model is unknown, 409 while
        another agent run is running, and 500 when the run's thread can't start.
        """
        _, pcap, _ = get_capture(body.capture_id)
        req = requirement(body.requirement_id)
        found = store.approved_skill_for(req.id)
        if found is None:
            raise HTTPException(422, f"No approved skill covers {req.id}.")
        skill, skill_version = found
        if body.model not in {m["id"] for m in models()}:
            raise HTTPException(422, f"Unknown model {body.model}.")
        try:
            provider = chat_provider(body.model)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        records, non_dis = records_of(pcap)
        ctx = AgentContext(
            store=store, capture_id=body.capture_id, records=records, non_dis=non_dis, requirement=req, skill=skill
        )
        with agent_lock:
            running = store.running_agent_run()
            if running is not None:
                raise HTTPException(409, f"Agent run {running} is still running.")
            run_id = store.add_agent_run(body.capture_id, req.id, skill.name, skill_version, body.model, body.think)
            stop_events[run_id] = threading.Event()
        try:
            threading.Thread(
                target=finish_agent, args=(run_id, provider, ctx, body.think), name=f"agent-run-{run_id}", daemon=True
            ).start()
        except Exception as exc:
            _log.exception("could not start agent run %s", run_id)
            error = f"Couldn't start the agent run: {exc}"
            store.finish_agent_run(run_id, "failed", [], "", error, 0)
            with agent_lock:
                stop_events.pop(run_id, None)
            raise HTTPException(500, error) from exc
        return {"id": run_id}

    def get_agent_run(run_id: int) -> dict:
        try:
            return store.agent_run(run_id)
        except KeyError:
            raise HTTPException(404, f"no agent run {run_id}") from None

    @app.get("/agent-runs")
    def list_all_agent_runs(limit: Annotated[int | None, Query(ge=1)] = None) -> list[dict]:
        """Lists agent runs without their steps, newest first: every run, or the newest `limit`."""
        return store.agent_runs(limit=limit)

    @app.get("/agent-runs/{run_id}")
    def read_agent_run(run_id: int) -> dict:
        """Returns an agent run with its steps, a `score` (null while running or without planted faults), and `proposed`.

        `score` holds only the row for the run's requirement. `proposed` lists the rules that the run's `propose_rule` calls stored, with their current status.
        """
        run = get_agent_run(run_id)
        planted = get_planted(run["capture_id"])
        scored = None
        if run["status"] != "running" and run["findings"] is not None:
            # A run checks one requirement, so other requirements' planted faults aren't its misses.
            found = score_findings([Finding.model_validate(f) for f in run["findings"]], planted)
            scored = None if found is None else [s for s in found if s.requirement == run["requirement_id"]]
        named = {
            (step["content"]["result"]["rule_id"], step["content"]["result"]["version"])
            for step in run["steps"]
            if step["kind"] == "tool"
            and step["content"].get("name") == "propose_rule"
            and "rule_id" in step["content"].get("result", {})
        }
        proposed = [r.model_dump(mode="json") for r in store.rules() if (r.id, r.version) in named]
        return {**run, "score": None if scored is None else [s.model_dump() for s in scored], "proposed": proposed}

    @app.get("/captures/{capture_id}/agent-runs")
    def list_agent_runs(capture_id: int) -> list[dict]:
        """Lists the capture's agent runs without their steps, newest first."""
        get_planted(capture_id)
        return store.agent_runs(capture_id)

    @app.post("/agent-runs/{run_id}/stop")
    def stop_agent_run(run_id: int) -> dict:
        """Asks a running agent run to stop after its current step. Returns 409 unless the run is running."""
        get_agent_run(run_id)
        with agent_lock:
            stop = stop_events.get(run_id)
        if stop is None:
            raise HTTPException(409, f"Agent run {run_id} isn't running.")
        stop.set()
        return {"stopping": True}

    @app.post("/runs")
    def create_run(body: RunRequest) -> dict:
        """Evaluates the approved rules over a capture; returns the run, plus `score` when faults were planted."""
        _, pcap, _ = get_capture(body.capture_id)
        records, _ = records_of(pcap)
        rules = store.approved_rules()
        verdicts = evaluate(rules, records)
        return run_view(store.run(store.add_run(body.capture_id, verdicts)))

    @app.get("/runs")
    def list_runs() -> list[dict]:
        """Lists runs, newest first."""
        return store.runs()

    @app.get("/runs/{run_id}")
    def read_run(run_id: int) -> dict:
        """Returns a run with its verdicts, cached explanations, and a `score` when faults were planted."""
        return run_view(get_run(run_id))

    @app.get("/runs/{run_id}/export.json")
    def export_json(run_id: int) -> list[dict]:
        """Exports one row per verdict as JSON."""
        return export_rows(run_id)

    @app.get("/runs/{run_id}/export.csv")
    def export_csv(run_id: int) -> Response:
        """Exports one row per verdict as CSV; cites and packets are joined with semicolons."""
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=_EXPORT_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for row in export_rows(run_id):
            writer.writerow(
                {**row, "cites": ";".join(row["cites"]), "packets": ";".join(map(str, row["packets"]))}
                | {"explanation": row["explanation"] or ""}
            )
        return Response(
            out.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="run-{run_id}.csv"'},
        )

    @app.post("/runs/{run_id}/verdicts/{rule_id}/explain")
    def explain_verdict(run_id: int, rule_id: str) -> dict:
        """Explains a failing verdict with the LLM, once; later calls return the cached text."""
        run = get_run(run_id)
        verdict = next((v for v in run["verdicts"] if v.rule_id == rule_id), None)
        if verdict is None:
            raise HTTPException(404, f"run {run_id} has no verdict for {rule_id}")
        if verdict.outcome != "fail":
            raise HTTPException(400, f"verdict is {verdict.outcome}; only failing verdicts are explained")
        cached = store.explanation(run_id, rule_id)
        if cached is not None:
            return {"rule_id": rule_id, "explanation": cached}
        rule = next(r for r in store.rules() if r.id == rule_id and r.version == verdict.rule_version)
        _, pcap, _ = get_capture(run["capture_id"])
        wanted = set(verdict.packets[:_EXPLAIN_RECORDS])
        records = [r for r in records_of(pcap)[0] if r["index"] in wanted]
        try:
            text = explain(provider, verdict, rule, requirement(rule.cites[0]), records)
        except ProviderError as exc:
            raise HTTPException(502, str(exc)) from exc
        store.set_explanation(run_id, rule_id, text)
        return {"rule_id": rule_id, "explanation": text}

    @app.get("/rules")
    def list_rules(status: str | None = None) -> list[dict]:
        """Lists rule versions, optionally by `status`, each with its critiques."""
        return [rule_view(r) for r in store.rules(status)]

    @app.post("/requirements/{req_id}/draft")
    def draft(req_id: str) -> Any:
        """Drafts rules for a requirement and critiques each; returns `[{rule, critique, critique_error}]`."""
        req = requirement(req_id)
        if req_id in manifest:
            raise HTTPException(409, f"{req_id} is already covered by JANETT")
        if req.drafting == "later":
            raise HTTPException(409, f"{req_id} is not drafted yet")
        excerpts = search(store, f"{req.title} {req.text}", k=_EXCERPTS)
        try:
            drafts = draft_rules(provider, req, excerpts)
        except DraftError as exc:
            return JSONResponse({"errors": exc.errors, "raw": exc.raw}, status_code=502)
        items = []
        for rule in (store.add_rule(d) for d in drafts):
            try:
                result = critique(provider, rule, req, excerpts)
                store.add_critique(rule.id, rule.version, result.verdict, result.remarks)
                crit, err = result.model_dump(), None
            except ProviderError as exc:
                crit, err = None, str(exc)
            items.append({"rule": rule.model_dump(mode="json"), "critique": crit, "critique_error": err})
        return items

    def change_status(rule_id: str, version: int, status: str) -> dict:
        try:
            return rule_view(store.set_status(rule_id, version, status))
        except KeyError as exc:
            raise HTTPException(404, str(exc.args[0])) from exc
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/rules/{rule_id}/{version}/review")
    def review_rule(rule_id: str, version: int) -> dict:
        """Moves a draft rule to reviewed."""
        return change_status(rule_id, version, "reviewed")

    @app.post("/rules/{rule_id}/{version}/approve")
    def approve_rule(rule_id: str, version: int) -> dict:
        """Moves a reviewed rule to approved."""
        return change_status(rule_id, version, "approved")

    @app.post("/rules/{rule_id}/{version}/retire")
    def retire_rule(rule_id: str, version: int) -> dict:
        """Moves an approved rule to retired, so runs stop using it. Returns 409 unless the rule is approved."""
        return change_status(rule_id, version, "retired")

    @app.put("/rules/{rule_id}/{version}")
    def edit_rule(rule_id: str, version: int, body: RuleDraft) -> dict:
        """Edits a rule; editing an approved or retired rule stores a new draft version. Returns the stored rule."""
        current = next((r for r in store.rules() if r.id == rule_id and r.version == version), None)
        if current is None:
            raise HTTPException(404, f"no rule {rule_id} version {version}")
        rule = Rule(**body.model_dump(), version=version, status="draft", author=current.author)
        return rule_view(store.edit_rule(rule_id, version, rule))

    def skill_view(item: dict) -> dict:
        return {**item, "skill": item["skill"].model_dump()}

    @app.get("/skills")
    def list_skills() -> list[dict]:
        """Lists every skill version as `{name, version, status, skill}`, without the text."""
        return [skill_view(s) for s in store.skills()]

    @app.get("/skills/{name}/{version}")
    def read_skill(name: str, version: int) -> dict:
        """Returns one skill version with its `SKILL.md` text."""
        try:
            return skill_view(store.skill(name, version))
        except KeyError as exc:
            raise HTTPException(404, str(exc.args[0])) from exc

    @app.post("/skills/{name}")
    def edit_skill(name: str, body: SkillRequest) -> dict:
        """Stores `text` as a new draft version of skill `name`. Returns 422 if it doesn't parse or names another skill."""
        try:
            skill = parse_skill(body.text)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if skill.name != name:
            raise HTTPException(422, f"frontmatter name {skill.name!r} does not match {name!r}")
        return skill_view(store.skill(name, store.add_skill(skill)))

    def change_skill_status(name: str, version: int, status: str) -> dict:
        try:
            return skill_view(store.set_skill_status(name, version, status))
        except KeyError as exc:
            raise HTTPException(404, str(exc.args[0])) from exc
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/skills/{name}/{version}/review")
    def review_skill(name: str, version: int) -> dict:
        """Moves a draft skill to reviewed."""
        return change_skill_status(name, version, "reviewed")

    @app.post("/skills/{name}/{version}/approve")
    def approve_skill(name: str, version: int) -> dict:
        """Moves a reviewed skill to approved, so agent runs can use it."""
        return change_skill_status(name, version, "approved")

    @app.post("/skills/{name}/{version}/retire")
    def retire_skill(name: str, version: int) -> dict:
        """Moves an approved skill to retired. Returns 409 unless the skill is approved."""
        return change_skill_status(name, version, "retired")

    return app
