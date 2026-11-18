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
from typing import Annotated, Any, Literal

from fastapi import Body, Depends, FastAPI, Form, Header, HTTPException, Query, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Discriminator, Field, Tag, ValidationError

from janett_ai import llm
from janett_ai.core.agent.loop import AgentResult
from janett_ai.core.agent.roles import MAX_ROUNDS, RunSettings, run_roles
from janett_ai.core.agent.tools import AgentContext, effective_tools
from janett_ai.core.capture import DEFAULT_DIS_PORTS, PcapError, looks_like_pcap, read_pcap
from janett_ai.core.chunks import is_number
from janett_ai.core.citations import page_label, resolve, rule_citations
from janett_ai.core.drafting import DraftError, critique, draft_rules, explain
from janett_ai.core.embeddings import Embedder, EmbeddingWorker
from janett_ai.core.generate import Scenario, generate, hello_world
from janett_ai.core.ipv6.csv_import import CsvError, Labels, ipv6_csv_records
from janett_ai.core.ipv6.generate import generate_ipv6, ipv6_hello_world, notebook_example
from janett_ai.core.ipv6.packets import ipv6_records
from janett_ai.core.manual import ManualVerdict, merge_flags
from janett_ai.core.provider import ChatProvider, Provider, ProviderError
from janett_ai.core.records import Protocol, capture_records, fields_for
from janett_ai.core.requirements import Requirement, load_requirements
from janett_ai.core.rules.evaluate import evaluate
from janett_ai.core.rules.model import Rule, RuleDraft
from janett_ai.core.score import (
    LABELS_REQUIREMENT,
    Finding,
    RequirementScore,
    score,
    score_findings,
    score_labels,
    score_manual,
)
from janett_ai.core.search import related_standard, search_passages, search_standard
from janett_ai.core.sections import packet_sections
from janett_ai.core.skills import parse_skill
from janett_ai.core.spec import index_pdf, index_rfcs, search, spec_indexed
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
    """`critic` is `auto` for the default critic of `model`, `none` for no critic, or a model ID.

    `rounds` is ignored: rounds are automatic, up to `MAX_ROUNDS` (D49). Older clients may still send it.
    """

    capture_id: int
    requirement_id: str
    model: str
    think: bool = False
    observer_budget: int = Field(8, ge=0, le=50)
    rounds: int | None = None
    critic: str = "auto"


class ManualReviewRequest(BaseModel):
    """A manual review: `verdicts`, or the older `flags`, which the server stores as fails."""

    seconds: int = Field(ge=0)
    verdicts: list[ManualVerdict] = []
    flags: list[Finding] = []


SCORE_FIELDS = ("planted", "detected", "false_alarms", "precision", "recall", "inconclusive")
# Only a manual review passes packets, so only Compare's manual side carries these.
PASS_FIELDS = ("passed_clean", "passed_faulty")
PROTOCOL_NAMES = {"dis": "DIS", "ipv6": "IPv6"}


def _article(name: str) -> str:
    """Returns the article for a protocol name: "an IPv6", "a DIS"."""
    return "an" if name[:1] in "AEIOU" else "a"


LABELS_TITLE = "All IPv6 checks"


class DisScenario(Scenario):
    protocol: Literal["dis"] = "dis"


class Ipv6Scenario(BaseModel):
    """What `POST /captures/generate` builds for IPv6. The same `seed` gives the same bytes."""

    protocol: Literal["ipv6"]
    packets: int = Field(12, ge=1, le=MAX_PACKET_ROWS)
    faults: list[str] = []
    seed: int = 0


def _scenario_protocol(value: Any) -> str:
    """Picks the scenario model; a body without `protocol` is a DIS scenario, as before slice 4."""
    protocol = value.get("protocol") if isinstance(value, dict) else getattr(value, "protocol", None)
    return protocol or "dis"


GenerateRequest = Annotated[
    Annotated[DisScenario, Tag("dis")] | Annotated[Ipv6Scenario, Tag("ipv6")], Discriminator(_scenario_protocol)
]


def _failing_packets(verdicts: list) -> set[int]:
    """Returns the packets that any verdict flags. An error verdict checked nothing, so it flags nothing."""
    return {p for v in verdicts if v.outcome != "error" for p in v.packets}


def create_app(
    store: Store,
    provider: Provider,
    api_key: str,
    manifest: set[str],
    dis_ports: frozenset[int] = DEFAULT_DIS_PORTS,
    spec_pdf: Path | None = None,
    chat_provider: Callable[[str], ChatProvider] = llm.chat_provider,
    models: Callable[[], list[dict]] = llm.available_models,
    embedder: Embedder | None = None,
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

    When `embedder` is set, an `EmbeddingWorker` embeds the passages of each corpus once it is chunked, so search can
    match meaning, and `POST /embeddings/refresh` wakes it. Without an embedder, or when it fails, search uses keywords only.
    """
    indexing = threading.Event()  # set while the background index runs
    agent_lock = threading.Lock()  # makes the running check and the insert of a new run atomic
    stop_events: dict[int, threading.Event] = {}  # one per running agent run
    store.fail_running_agent_runs("interrupted by a restart")

    worker = EmbeddingWorker(store, embedder) if embedder is not None and store.vectors_available else None

    def index_spec(path: Path) -> None:
        try:
            index_pdf(store, path)
        except Exception:  # noqa: BLE001 - a bad PDF must not stop the app
            _log.exception("could not index %s; running without the spec", path)
        finally:
            indexing.clear()
        if worker is not None:
            worker.wake()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            index_rfcs(store)  # two small text files; idempotent by sha256
        except Exception:  # noqa: BLE001 - a bad index must not stop the app
            _log.exception("could not index the IPv6 RFCs; running without them")
        if spec_pdf is not None:
            indexing.set()
            threading.Thread(target=index_spec, args=(spec_pdf,), name="spec-index", daemon=True).start()
        if worker is not None:
            worker.start()
        try:
            yield
        finally:
            if worker is not None:
                worker.stop()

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

    def get_capture(capture_id: int) -> dict:
        try:
            return store.capture_row(capture_id)
        except KeyError:
            raise HTTPException(404, f"no capture {capture_id}") from None

    def get_planted(capture_id: int):
        """Returns the capture's planted faults without loading its pcap bytes."""
        try:
            return store.planted(capture_id)
        except KeyError:
            raise HTTPException(404, f"no capture {capture_id}") from None

    def get_info(capture_id: int) -> dict:
        """Returns the capture's name, protocol, format, planted faults, and labels, without its bytes."""
        try:
            return store.capture_info(capture_id)
        except KeyError:
            raise HTTPException(404, f"no capture {capture_id}") from None

    def findings_score(info: dict, findings: list[Finding]) -> list[RequirementScore] | None:
        """Scores findings against a capture's ground truth, or returns None when it has none.

        A labeled capture gets one `IP6.*` row over the union of the flagged packets. Packets that only
        inconclusive findings flag count as `inconclusive` and nothing else.
        """
        if info["labels"] is not None:
            confirmed = {p for f in findings if f.status == "confirmed" for p in f.packets}
            unsure = {p for f in findings if f.status == "inconclusive" for p in f.packets}
            return [score_labels(confirmed, info["labels"], unsure)]
        return score_findings(findings, info["planted"])

    def get_run(run_id: int) -> dict:
        try:
            return store.run(run_id)
        except KeyError:
            raise HTTPException(404, f"no run {run_id}") from None

    def rule_view(rule: Rule) -> dict:
        return {
            **rule.model_dump(mode="json"),
            "critiques": store.critiques(rule.id, rule.version),
            "resolved_citations": [c.model_dump(mode="json") for c in rule_citations(store, rule)],
        }

    def run_view(run: dict) -> dict:
        verdicts = [
            {**v.model_dump(mode="json"), "explanation": store.explanation(run["id"], v.rule_id)}
            for v in run["verdicts"]
        ]
        view = {**run, "verdicts": verdicts}
        info = get_info(run["capture_id"])
        if info["planted"] is not None:
            named = {(v.rule_id, v.rule_version) for v in run["verdicts"]}
            rules = [r for r in store.rules() if (r.id, r.version) in named]
            view["score"] = [s.model_dump() for s in score(run["verdicts"], rules, info["planted"])]
        elif info["labels"] is not None:
            view["score"] = [score_labels(_failing_packets(run["verdicts"]), info["labels"]).model_dump()]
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

    def records_of(capture: dict) -> tuple[list[dict], int]:
        """Returns a stored capture's records and its count of frames that aren't its protocol's.

        Raises `PcapError` or `CsvError` when the bytes can't be read.
        """
        data = capture["pcap"]
        if capture["protocol"] == "dis":
            return capture_records(read_pcap(data), dis_ports)
        if capture["format"] == "csv":
            return ipv6_csv_records(data)[0], 0
        return ipv6_records(data)

    def count_stored_packets() -> None:
        """Counts the packets of captures stored before the count was, once, so listings never parse."""
        for capture_id in store.uncounted_captures():
            try:
                packets = len(records_of(store.capture_row(capture_id))[0])
            except (PcapError, CsvError):
                _log.warning("capture %s can't be read; listing it with 0 packets", capture_id, exc_info=True)
                packets = 0
            store.set_capture_packets(capture_id, packets)

    count_stored_packets()

    def stored_capture(
        name: str,
        data: bytes,
        planted,
        protocol: Protocol = "dis",
        fmt: str = "pcap",
        labels: Labels | None = None,
    ) -> dict:
        """Stores a capture and returns its summary. Raises `HTTPException` 422 for an unreadable or empty upload.

        A CSV's `Compliance_Truth` column becomes `labels`, unless the CSV has no labeled row.
        """
        skipped = 0
        try:
            if protocol == "dis":
                capture = read_pcap(data)
                records, other = capture_records(capture, dis_ports)
                skipped = capture.skipped_frames
                if not capture.datagrams and ipv6_records(data)[0]:
                    raise HTTPException(422, "This capture holds IPv6 packets, not DIS. Choose IPv6.")
            elif fmt == "csv":
                records, parsed = ipv6_csv_records(data)
                other, labels = 0, labels or (parsed if parsed.labeled else None)
            else:
                records, other = ipv6_records(data)
                if not records and read_pcap(data).datagrams:
                    raise HTTPException(422, "This capture holds IPv4 packets, such as DIS, not IPv6. Choose DIS.")
        except (PcapError, CsvError) as exc:
            raise HTTPException(422, str(exc)) from exc
        if protocol == "ipv6" and not records:
            raise HTTPException(422, "The upload has no IPv6 packets.")
        capture_id = store.add_capture(
            name, data, planted, protocol=protocol, format=fmt, labels=labels, packets=len(records)
        )
        return {
            "id": capture_id,
            "name": name,
            "protocol": protocol,
            "format": fmt,
            "datagrams": len(records),
            "packets": len(records),
            "skipped_frames": skipped,
            "non_dis": other,
            "labeled": labels is not None,
        }

    @app.get("/health")
    def health() -> dict:
        """Reports liveness, whether the spec PDF is indexed, the LLM in use, and each corpus's embedding state.

        A corpus is `indexing`, `embedding`, `ready`, or `failed`. Without an embedder, `ready` means chunked.
        """
        indexed = not indexing.is_set() and spec_indexed(store)
        if worker is not None:
            corpora = worker.status()
        else:
            corpora = {c: "ready" if store.chunk_count(c) else "indexing" for c in store.embedding_corpora()}
        return {"ok": True, "status": "ok", "spec_indexed": indexed, "llm": provider.name, "corpora": corpora}

    @app.post("/embeddings/refresh", status_code=202)
    def refresh_embeddings() -> dict:
        """Wakes the embedding worker to embed new or changed passages now. Returns at once."""
        if worker is not None:
            worker.wake()
        return {"status": "accepted"}

    @app.get("/requirements")
    def list_requirements(protocol: Protocol | None = None) -> list[dict]:
        """Lists requirements, each with `protocol`, `covered_by_janett`, and the IDs of its approved rules.

        Lists every protocol's requirements unless `protocol` is set.
        """
        approved = {p: store.approved_rules(p) for p in PROTOCOL_NAMES}
        return [
            {
                **r.model_dump(),
                "covered_by_janett": r.id in manifest,
                "approved_rules": [rule.id for rule in approved[r.protocol] if r.id in rule.cites],
            }
            for r in requirements.values()
            if protocol is None or r.protocol == protocol
        ]

    @app.get("/standard-requirements")
    def list_standard_requirements(
        q: str = "",
        level: Literal["shall", "should", "may"] | None = None,
        status: str | None = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict:
        """Lists the imported standard requirements as `{total, rows}`.

        Without `q`, rows come ordered by `requirement_id` and `total` is exact (`ranked` is false). With it, the best
        matches come first, by words and meaning, `total` is the length of the fused ranking, and `ranked` is true.
        `level` and `status` filter either way. `limit` and `offset` page the result.
        """
        if not q.strip():
            total, rows = store.standard_requirements(level=level, status=status, limit=limit, offset=offset)
            return {"total": total, "rows": rows, "ranked": False}
        depth = offset + limit
        found = search_standard(store, embedder, q, level=level, status=status, k=2 * depth, candidates=depth)
        return {"total": len(found), "rows": found[offset : offset + limit], "ranked": True}

    @app.get("/requirements/{req_id}/related")
    def related_requirements(req_id: str, k: Annotated[int, Query(ge=1, le=20)] = 5) -> list[dict]:
        """Returns the `k` standard requirements nearest to the requirement, closest first. Empty without vectors."""
        req = next((r for r in load_requirements("ipv6") if r.id == req_id), None) or requirement(req_id)
        return related_standard(store, embedder, req, k)

    @app.get("/passages")
    def search_corpus(
        corpus: Literal["dis", "ipv6"], q: str = "", k: Annotated[int, Query(ge=1, le=50)] = 10
    ) -> list[dict]:
        """Returns up to `k` passages of the corpus that match `q`, each with `chunk_id`, `page`, and `text`."""
        return [
            {"chunk_id": c.chunk_id, "page": c.page, "text": c.text}
            for c in search_passages(store, embedder, q, corpus, k)
        ]

    @app.post("/captures")
    def upload_capture(file: UploadFile, protocol: Annotated[Protocol, Form()] = "dis") -> dict:
        """Stores an uploaded capture and returns its summary.

        The summary is `{id, name, protocol, format, datagrams, packets, skipped_frames, non_dis, labeled}`.
        `packets` counts the records of the capture's protocol, and `datagrams` is the same number.
        `non_dis` counts the frames of other protocols. A DIS upload is a classic pcap. An IPv6 upload is
        a classic pcap or, when its name ends in `.csv` or its bytes aren't a pcap, a notebook-format CSV.

        Returns 422 for a file that can't be read as `protocol` and for an IPv6 upload with no IPv6 packets.
        """
        data = file.file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, f"upload exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
        name = file.filename or "upload"
        if protocol == "ipv6" and (name.lower().endswith(".csv") or not looks_like_pcap(data)):
            return stored_capture(name, data, None, "ipv6", "csv")
        return stored_capture(name, data, None, protocol)

    @app.post("/captures/generate")
    def generate_capture(scenario: GenerateRequest) -> dict:
        """Generates a demo capture with planted faults and returns its summary plus `planted`."""
        if isinstance(scenario, Ipv6Scenario):
            try:
                pcap, planted = generate_ipv6(scenario.packets, scenario.faults, scenario.seed)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            name = f"generated-ipv6-seed{scenario.seed}" + "".join(f"-{f}" for f in scenario.faults)
            summary = stored_capture(name, pcap, planted, "ipv6")
        else:
            pcap, planted = generate(scenario)
            name = f"generated-seed{scenario.seed}" + "".join(f"-{f}" for f in scenario.faults)
            summary = stored_capture(name, pcap, planted)
        return {**summary, "planted": [p.model_dump() for p in planted]}

    @app.post("/captures/hello-world/notebook-example")
    def notebook_example_capture() -> dict:
        """Stores the notebook's example CSV with its `Compliance_Truth` labels, like `POST /captures`."""
        return {
            **stored_capture("Hello world: notebook example", notebook_example(), None, "ipv6", "csv"),
            "planted": [],
        }

    @app.post("/captures/hello-world/{requirement_id}")
    def hello_world_capture(requirement_id: str) -> dict:
        """Generates the smallest capture that plants one requirement's fault, like `POST /captures/generate`."""
        req = requirement(requirement_id)
        if req.hello_world is None:
            raise HTTPException(422, f"{req.id} has no hello world yet.")
        name = f"Hello world: {req.id} {req.title}"
        if req.protocol == "ipv6":
            fmt, data, truth = ipv6_hello_world(req.id)
            planted = None if isinstance(truth, Labels) else truth
            labels = truth if isinstance(truth, Labels) else None
            summary = stored_capture(name, data, planted, "ipv6", fmt, labels)
        else:
            _, data, planted = hello_world(req.id)
            summary = stored_capture(name, data, planted)
        return {**summary, "planted": [p.model_dump() for p in planted or []]}

    @app.get("/captures")
    def list_captures() -> list[dict]:
        """Lists captures as `{id, name, created, size, protocol, format, packets, has_planted, labeled, fault_kinds}`.

        `packets` counts the records of the capture's protocol. `fault_kinds` names the planted faults.
        """
        return store.captures()  # the counts were stored at upload; parsing here would load every BLOB

    @app.get("/captures/{capture_id}/pcap")
    def download_capture(capture_id: int) -> Response:
        """Downloads the stored bytes: the pcap, or the CSV an IPv6 capture came from."""
        capture = get_capture(capture_id)
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in capture["name"])
        return Response(
            capture["pcap"],
            media_type="text/csv" if capture["format"] == "csv" else "application/vnd.tcpdump.pcap",
            headers={"Content-Disposition": f'attachment; filename="{safe}"'},
        )

    @app.get("/captures/{capture_id}/packets")
    def list_packets(capture_id: int) -> dict:
        """Lists the capture's records in order, capped at 5000.

        The response has `protocol`, `columns` (the field names of that protocol), `rows`, `non_dis`
        (frames of other protocols), and `truncated`.
        """
        capture = get_capture(capture_id)
        records, other = records_of(capture)
        return {
            "protocol": capture["protocol"],
            "columns": list(fields_for(capture["protocol"])),
            "rows": records[:MAX_PACKET_ROWS],
            "non_dis": other,
            "truncated": len(records) > MAX_PACKET_ROWS,
        }

    @app.get("/captures/{capture_id}/packets/{index}")
    def read_packet(capture_id: int, index: int) -> dict:
        """Returns one packet as protocol sections, for the packet inspector.

        `index` is the record's `index`, as the packet list shows it. The response has `index`, `protocol`, and
        `sections`: each has `key`, `title`, `fields` (`name`, `label`, `value`, and `raw`), and `hex`, which is
        None for a CSV capture and for derived sections. Returns 404 for an unknown capture or packet.
        """
        capture = get_capture(capture_id)
        records, _ = records_of(capture)
        if not any(r["index"] == index for r in records):
            raise HTTPException(404, f"no packet {index} in capture {capture_id}")
        sections = packet_sections(capture["protocol"], capture["format"], capture["pcap"], index)
        return {
            "index": index,
            "protocol": capture["protocol"],
            "sections": [s.model_dump() for s in sections],
        }

    def review_view(review: dict) -> dict:
        scored = score_manual(review["verdicts"], get_info(review["capture_id"]))
        return {
            **review,
            "verdicts": [v.model_dump() for v in review["verdicts"]],
            "flags": [f.model_dump() for f in review["flags"]],
            "score": None if scored is None else [s.model_dump() for s in scored],
        }

    @app.post("/captures/{capture_id}/manual-reviews")
    def create_manual_review(capture_id: int, body: ManualReviewRequest) -> dict:
        """Stores a manual review; returns it with a `score`, or null without planted faults.

        The body holds `verdicts`. The older `flags` are still accepted and stored as fails, with the note
        as the reason, or "No reason recorded" when the note is empty.

        Returns 422 for a verdict that names an unknown requirement, a requirement of another
        protocol than the capture's, a packet index that isn't a record of the capture, or a field
        that the requirement doesn't list. It also returns 422 when one packet gets two verdicts for
        one requirement. A manual flag is always confirmed, so a flag with another `status` or with a
        `reason` gets a 422 too.
        """
        capture = get_capture(capture_id)
        protocol = PROTOCOL_NAMES[capture["protocol"]]
        indexes = {r["index"] for r in records_of(capture)[0]}
        verdicts = list(body.verdicts)
        for flag in body.flags:
            if flag.status != "confirmed" or flag.reason:
                raise HTTPException(422, "A manual flag is always confirmed; leave out status and reason.")
        merged = merge_flags((f.requirement, f.packets, f.note) for f in body.flags)
        verdicts += [
            ManualVerdict(requirement=requirement, packets=[packet], verdict="fail", reason=reason)
            for (requirement, packet), reason in merged.items()
        ]
        seen: set[tuple[str, int]] = set()
        for v in verdicts:
            if v.requirement not in requirements:
                raise HTTPException(422, f"no requirement {v.requirement}")
            if requirements[v.requirement].protocol != capture["protocol"]:
                raise HTTPException(422, f"{v.requirement} isn't {_article(protocol)} {protocol} requirement")
            if v.field is not None and v.field not in requirements[v.requirement].fields:
                raise HTTPException(422, f"{v.requirement} has no field {v.field}")
            unknown = [p for p in v.packets if p not in indexes]
            if unknown:
                raise HTTPException(422, f"no {protocol} packet with index {unknown[0]} in capture {capture_id}")
            for p in v.packets:
                if (v.requirement, p) in seen:
                    raise HTTPException(422, f"packet {p} has two verdicts for {v.requirement}")
                seen.add((v.requirement, p))
        return review_view(store.manual_review(store.add_manual_review(capture_id, body.seconds, verdicts)))

    @app.get("/captures/{capture_id}/manual-reviews")
    def list_manual_reviews(capture_id: int) -> list[dict]:
        """Lists the capture's manual reviews, newest first."""
        get_planted(capture_id)
        return store.manual_reviews(capture_id)

    @app.get("/manual-reviews/{review_id}")
    def read_manual_review(review_id: int) -> dict:
        """Returns a manual review with its `verdicts`, its `flags` (the fails, for older clients), and a `score`.

        The score is null without planted faults.
        """
        try:
            review = store.manual_review(review_id)
        except KeyError:
            raise HTTPException(404, f"no manual review {review_id}") from None
        return review_view(review)

    @app.get("/captures/{capture_id}/compare")
    def compare(capture_id: int) -> dict:
        """Compares manual review, AI agent, and approved rules, per requirement.

        Each side is null when it has not run. Its score fields are null when the capture has no ground truth.
        The manual side adds the pass counts, `passed_clean` and `passed_faulty`, and `manual_reason`, your reason for
        each packet you failed. The AI side adds `agent_reason`, the agent's reason for each packet it flagged.
        A labeled capture has one row, `IP6.*`, that scores each side's flagged packets across every IPv6 requirement.
        Other captures have one row per drafted requirement of the capture's protocol.
        """
        info = get_info(capture_id)
        has_truth = info["planted"] is not None or info["labels"] is not None

        def side(rows: list[dict] | None, requirement_id: str, fields=SCORE_FIELDS, **extra) -> dict:
            row = next((r for r in rows or [] if r["requirement"] == requirement_id), None)
            if not has_truth:
                counts = dict.fromkeys(fields)
            elif row is None:
                counts = {k: None if k in ("precision", "recall") else 0 for k in fields}
            else:
                counts = {k: row[k] for k in fields}
            return {**counts, **extra}

        def manual_reasons(requirement_id: str) -> dict[str, str]:
            """Maps each failed packet to the reviewer's reason. A labeled row spans every requirement."""
            reasons: dict[str, list[str]] = {}
            for v in manual_verdicts:
                if v.verdict == "fail" and (info["labels"] is not None or v.requirement == requirement_id):
                    for p in v.packets:
                        reasons.setdefault(str(p), []).append(v.reason)
            return {p: "; ".join(dict.fromkeys(r)) for p, r in reasons.items()}

        def agent_reasons(runs: list[dict], requirement_id: str) -> dict[str, str]:
            """Maps each packet the agent flagged to its reason: the observer's latest explanation for the packet,
            or else the finding's note. A labeled row spans every requirement."""
            reasons: dict[str, list[str]] = {}
            for run in runs:
                explained: dict[int, str] = {}
                for step in store.agent_run(run["id"])["steps"]:
                    obs = step["content"]
                    if step["kind"] == "observation" and str(obs.get("explanation") or "").strip():
                        explained[obs["packet"]] = obs["explanation"]
                for f in run["findings"] or []:
                    finding = Finding.model_validate(f)
                    if info["labels"] is None and finding.requirement != requirement_id:
                        continue
                    for p in finding.packets:
                        reason = explained.get(p) or finding.note
                        if reason.strip():
                            reasons.setdefault(str(p), []).append(reason)
            return {p: "; ".join(dict.fromkeys(r)) for p, r in reasons.items()}

        reviews = store.manual_reviews(capture_id)
        manual_verdicts: list[ManualVerdict] = []
        manual_rows = None
        if reviews:
            manual_verdicts = store.manual_review(reviews[0]["id"])["verdicts"]
            scored = score_manual(manual_verdicts, info)
            manual_rows = [s.model_dump() for s in scored or []]
        capture_runs = [r for r in store.runs() if r["capture_id"] == capture_id]
        rules_view = run_view(store.run(capture_runs[0]["id"])) if capture_runs else None
        agent_done = [r for r in store.agent_runs(capture_id) if r["status"] == "done"]
        if info["labels"] is not None:
            targets = [(LABELS_REQUIREMENT, LABELS_TITLE)]
        else:
            targets = [
                (r.id, r.title) for r in requirements.values() if r.protocol == info["protocol"] and r.drafting == "now"
            ]
        rows = []
        for target_id, title in targets:
            # Each requirement counts its newest finished run. A labeled capture's one row spans every requirement.
            newest: dict[str, dict] = {}
            for r in agent_done:
                newest.setdefault(r["requirement_id"], r)
            ai_runs = (
                sorted(newest.values(), key=lambda r: r["id"], reverse=True)
                if info["labels"] is not None
                else [newest[target_id]]
                if target_id in newest
                else []
            )
            ai = None
            if ai_runs:
                found = findings_score(info, [Finding.model_validate(f) for r in ai_runs for f in r["findings"] or []])
                ai = side(
                    [s.model_dump() for s in found or []],
                    target_id,
                    seconds=sum(r["seconds"] or 0 for r in ai_runs)
                    if info["labels"] is not None
                    else ai_runs[0]["seconds"],
                    run_id=ai_runs[0]["id"],
                    model=ai_runs[0]["model"],
                    agent_reason=agent_reasons(ai_runs, target_id),
                )
            rows.append(
                {
                    "requirement": target_id,
                    "title": title,
                    "manual": None
                    if manual_rows is None
                    else side(
                        manual_rows,
                        target_id,
                        SCORE_FIELDS + PASS_FIELDS,
                        seconds=reviews[0]["seconds"],
                        review_id=reviews[0]["id"],
                        manual_reason=manual_reasons(target_id),
                    ),
                    "ai": ai,
                    "rules": None
                    if rules_view is None
                    else side(rules_view.get("score"), target_id, run_id=rules_view["id"]),
                }
            )
        return {"capture_id": capture_id, "has_ground_truth": has_truth, "rows": rows}

    @app.get("/models")
    def list_models() -> list[dict]:
        """Lists the models that agent runs accept, as `{id, label, default}`."""
        return models()

    def finish_agent(
        run_id: int,
        provider: ChatProvider,
        critic: ChatProvider | None,
        ctx: AgentContext,
        settings: RunSettings,
        think: bool,
        observer: ChatProvider | None = None,
    ) -> None:
        stop = stop_events[run_id]
        start = time.monotonic()
        result = AgentResult(status="failed", error="the run ended without a result")
        try:
            result = run_roles(
                provider,
                critic,
                ctx,
                settings,
                record=lambda kind, content, role, round: store.add_agent_step(run_id, kind, content, role, round),
                stop_requested=stop.is_set,
                think=think,
                observer=observer,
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
        skill covers the requirement or the model or critic is unknown, 409 while
        another agent run is running, and 500 when the run's thread can't start.
        An `auto` critic is `llm.default_critic` of the model, or none when that model isn't offered.
        """
        capture = get_capture(body.capture_id)
        req = requirement(body.requirement_id)
        if req.protocol != capture["protocol"]:
            raise HTTPException(
                422,
                f"{req.id} is a {PROTOCOL_NAMES[req.protocol]} requirement, "
                f"but capture {body.capture_id} holds {PROTOCOL_NAMES[capture['protocol']]} traffic.",
            )
        found = store.approved_skill_for(req.id)
        if found is None:
            raise HTTPException(422, f"No approved skill covers {req.id}.")
        skill, skill_version = found
        styled = store.approved_style()
        style, style_version = styled if styled else (None, None)
        offered = {m["id"] for m in models()}
        if body.model not in offered:
            raise HTTPException(422, f"Unknown model {body.model}.")
        if body.critic == "none":
            critic_model = None
        elif body.critic == "auto":
            critic_model = llm.default_critic(body.model)
            critic_model = critic_model if critic_model in offered else None
        elif body.critic in offered:
            critic_model = body.critic
        else:
            raise HTTPException(422, f"Unknown critic model {body.critic}.")
        observer_model = llm.default_observer(body.model)
        observer_model = observer_model if observer_model in offered else body.model
        try:
            provider = chat_provider(body.model)
            critic = None if critic_model is None else chat_provider(critic_model)
            observer = provider if observer_model == body.model else chat_provider(observer_model)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        settings = RunSettings(observer_budget=body.observer_budget)
        records, non_dis = records_of(capture)
        ctx = AgentContext(
            store=store,
            capture_id=body.capture_id,
            records=records,
            non_dis=non_dis,
            requirement=req,
            skill=skill,
            protocol=capture["protocol"],
            embedder=embedder,
            style=style.body if style else "",
        )
        with agent_lock:
            running = store.running_agent_run()
            if running is not None:
                raise HTTPException(409, f"Agent run {running} is still running.")
            try:
                run_id = store.add_agent_run(
                    body.capture_id,
                    req.id,
                    skill.name,
                    skill_version,
                    body.model,
                    body.think,
                    observer_budget=body.observer_budget,
                    rounds=MAX_ROUNDS,
                    critic_model=critic_model,
                    tools=effective_tools(skill, ctx.protocol),
                    observer_model=observer_model,
                    style_name=style.name if style else None,
                    style_version=style_version,
                )
            except Conflict as exc:
                raise HTTPException(409, str(exc)) from exc
            stop_events[run_id] = threading.Event()
        try:
            threading.Thread(
                target=finish_agent,
                args=(run_id, provider, critic, ctx, settings, body.think, observer),
                name=f"agent-run-{run_id}",
                daemon=True,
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

        `score` holds only the row for the run's requirement. `proposed` lists the rules that the run's `propose_rule` calls stored, with their current status and `resolved_citations`.
        `observations` holds the latest observation for each round, packet, and rule, and `decisions` the controller's
        decisions in order. The run's settings are `observer_budget`, `rounds` (the most rounds the run may take), and `critic_model`.
        """
        run = get_agent_run(run_id)
        info = get_info(run["capture_id"])
        scored = None
        if run["status"] != "running" and run["findings"] is not None:
            found = findings_score(info, [Finding.model_validate(f) for f in run["findings"]])
            if found is not None and info["labels"] is None:
                # A run checks one requirement, so other requirements' planted faults aren't its misses.
                found = [s for s in found if s.requirement == run["requirement_id"]]
            scored = found
        named = {
            (step["content"]["result"]["rule_id"], step["content"]["result"]["version"])
            for step in run["steps"]
            if step["kind"] == "tool"
            and step["content"].get("name") == "propose_rule"
            and "rule_id" in step["content"].get("result", {})
        }
        proposed = [
            {
                **r.model_dump(mode="json"),
                "resolved_citations": [c.model_dump(mode="json") for c in rule_citations(store, r)],
            }
            for r in store.rules()
            if (r.id, r.version) in named
        ]
        latest: dict[tuple, dict] = {}
        for step in run["steps"]:
            if step["kind"] == "observation":
                obs = step["content"]
                latest[(obs["round"], obs["packet"], obs["rule_id"])] = obs
        observations = [latest[key] for key in sorted(latest)]
        decisions = [step["content"] for step in run["steps"] if step["kind"] == "decision"]
        return {
            **run,
            "score": None if scored is None else [s.model_dump() for s in scored],
            "proposed": proposed,
            "observations": observations,
            "decisions": decisions,
        }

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
        capture = get_capture(body.capture_id)
        records, _ = records_of(capture)
        rules = store.approved_rules(capture["protocol"])
        verdicts = evaluate(rules, records, capture["protocol"])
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
        wanted = set(verdict.packets[:_EXPLAIN_RECORDS])
        records = [r for r in records_of(get_capture(run["capture_id"]))[0] if r["index"] in wanted]
        try:
            text = explain(provider, verdict, rule, requirement(rule.cites[0]), records)
        except ProviderError as exc:
            raise HTTPException(502, str(exc)) from exc
        store.set_explanation(run_id, rule_id, text)
        return {"rule_id": rule_id, "explanation": text}

    @app.get("/rules")
    def list_rules(status: str | None = None, protocol: Protocol | None = None) -> list[dict]:
        """Lists rule versions, optionally by `status` and `protocol`, each with its critiques and `resolved_citations`."""
        return [rule_view(r) for r in store.rules(status) if protocol is None or r.protocol == protocol]

    @app.get("/spec/{corpus}/pages/{page}")
    def read_spec_page(corpus: Literal["dis", "ipv6"], page: str) -> dict:
        """Returns one indexed spec page as `{corpus, page, label, text}`, or 404.

        A DIS `page` is a page number. An RFC `page` is a section label, such as `8200 §3`, URL-encoded.
        """
        key: int | str = page
        if corpus == "dis":
            if not is_number(page):
                raise HTTPException(404, f"no DIS page {page}")
            key = int(page)
        text = store.spec_page(corpus, key)
        if text is None:
            raise HTTPException(404, f"{page_label(corpus, key)} isn't indexed")
        return {"corpus": corpus, "page": key, "label": page_label(corpus, key), "text": text}

    @app.post("/requirements/{req_id}/draft")
    def draft(req_id: str) -> Any:
        """Drafts rules for a requirement and critiques each; returns `[{rule, critique, critique_error}]`."""
        req = requirement(req_id)
        if req_id in manifest:
            raise HTTPException(409, f"{req_id} is already covered by JANETT")
        if req.drafting == "later":
            raise HTTPException(409, f"{req_id} is not drafted yet")
        excerpts = search(store, f"{req.title} {req.text}", k=_EXCERPTS, corpus=req.protocol)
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
    def edit_rule(rule_id: str, version: int, body: Annotated[dict, Body()]) -> dict:
        """Edits a rule; editing an approved or retired rule stores a new draft version. Returns the stored rule.

        The body is a `RuleDraft`. A rule keeps its protocol: a body without `protocol` uses the rule's,
        and a body with another protocol gets a 422. A rule keeps its citations unless the body sends
        `citations`. A sent citation whose page, passage, or quote isn't in the indexed text gets a 422.
        """
        current = next((r for r in store.rules() if r.id == rule_id and r.version == version), None)
        if current is None:
            raise HTTPException(404, f"no rule {rule_id} version {version}")
        if body.get("protocol", current.protocol) != current.protocol:
            name = PROTOCOL_NAMES[current.protocol]
            raise HTTPException(422, f"{rule_id} is {_article(name)} {name} rule; an edit can't change its protocol")
        sent = "citations" in body
        if not sent:
            body = {**body, "citations": [c.model_dump(mode="json") for c in current.citations]}
        try:
            draft = RuleDraft.for_protocol(body, current.protocol)
        except ValidationError as exc:
            raise RequestValidationError(exc.errors(include_url=False)) from exc
        for citation in draft.citations if sent else []:  # kept citations pass through unchecked
            checked = resolve(store, citation)
            if checked.status == "invalid":
                raise HTTPException(422, checked.reason)
        rule = Rule(**draft.model_dump(), version=version, status="draft", author=current.author)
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
