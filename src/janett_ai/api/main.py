"""The deployed app, built from the environment. Run it with `uvicorn janett_ai.api.main:app`."""

import logging
import os
from pathlib import Path

from janett_ai.api.app import create_app
from janett_ai.core.capture import parse_dis_ports
from janett_ai.core.manifest import load_manifest
from janett_ai.core.spec import index_pdf
from janett_ai.core.store import Store
from janett_ai.llm import provider_from_env

_log = logging.getLogger(__name__)

_api_key = os.environ.get("JANETT_API_KEY")
if not _api_key:
    raise RuntimeError("JANETT_API_KEY is required")

try:
    _dis_ports = parse_dis_ports(os.environ.get("JANETT_DIS_PORTS", "3000"))
except ValueError as exc:
    raise ValueError(f"JANETT_DIS_PORTS: {exc}") from exc

_store = Store(os.environ.get("JANETT_DB", "/data/janett.db"))
_spec_pdf = os.environ.get("JANETT_SPEC_PDF")
if _spec_pdf and Path(_spec_pdf).exists():
    try:
        index_pdf(_store, Path(_spec_pdf))
    except Exception:  # noqa: BLE001 - a bad PDF must not stop the app
        _log.exception("could not index %s; starting without the spec", _spec_pdf)
_manifest_path = os.environ.get("JANETT_MANIFEST")

app = create_app(
    _store,
    provider_from_env(),
    _api_key,
    load_manifest(Path(_manifest_path) if _manifest_path else None),
    dis_ports=_dis_ports,
)
