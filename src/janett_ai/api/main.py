"""The deployed app, built from the environment. Run it with `uvicorn janett_ai.api.main:app`."""

import logging
import os
from pathlib import Path

from janett_ai.api.app import create_app
from janett_ai.core.capture import parse_dis_ports
from janett_ai.core.db import connect_with_retry, conninfo_from_env, redact
from janett_ai.core.embeddings import embedder_from_env
from janett_ai.core.manifest import load_manifest
from janett_ai.core.store import Store
from janett_ai.llm import provider_from_env

_api_key = os.environ.get("JANETT_API_KEY")
if not _api_key:
    raise RuntimeError("JANETT_API_KEY is required")

try:
    _dis_ports = parse_dis_ports(os.environ.get("JANETT_DIS_PORTS", "3000"))
except ValueError as exc:
    raise ValueError(f"JANETT_DIS_PORTS: {exc}") from exc

_conninfo = conninfo_from_env()
logging.getLogger(__name__).info("opening the database at %s", redact(_conninfo))
# The db service can still be starting. Compose waits for its health check, but a restart can race it.
_store = connect_with_retry(lambda: Store(_conninfo), timeout=60)
_spec_pdf = os.environ.get("JANETT_SPEC_PDF")
# The app indexes the spec in the background, so a large PDF can't delay startup.
_spec_path = Path(_spec_pdf) if _spec_pdf and Path(_spec_pdf).exists() else None
_manifest_path = os.environ.get("JANETT_MANIFEST")

app = create_app(
    _store,
    provider_from_env(),
    _api_key,
    load_manifest(Path(_manifest_path) if _manifest_path else None),
    dis_ports=_dis_ports,
    spec_pdf=_spec_path,
    embedder=embedder_from_env(),
)
