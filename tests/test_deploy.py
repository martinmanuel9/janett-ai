"""The Compose file, the Dockerfile, and the dependencies agree with the Postgres design. No Docker needed."""

import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = yaml.safe_load((ROOT / "compose.yaml").read_text())


def test_db_service_pins_image():
    db = COMPOSE["services"]["db"]
    assert db["image"] == "supabase/postgres:17.11.0.006"
    assert "ports" not in db


def test_api_waits_for_db():
    assert COMPOSE["services"]["api"]["depends_on"]["db"]["condition"] == "service_healthy"


def test_volumes_are_project_scoped():
    for name, volume in COMPOSE["volumes"].items():
        assert "name" not in (volume or {}), name


def test_api_runs_one_process():
    command = " ".join(COMPOSE["services"]["api"]["command"])
    dockerfile_cmd = [line for line in (ROOT / "Dockerfile").read_text().splitlines() if line.startswith("CMD")]
    assert dockerfile_cmd
    assert "--workers" not in command
    assert "--workers" not in dockerfile_cmd[-1]


def test_studio_is_loopback_only():
    studio = [s for s in COMPOSE["services"].values() if "studio" in s.get("profiles", [])]
    assert {s["image"].split(":")[0] for s in studio} == {"supabase/studio", "supabase/postgres-meta"}
    for service in studio:
        assert ":" in service["image"].split("/")[-1]
        assert all(str(port).startswith("127.0.0.1:") for port in service.get("ports", []))
    assert any(s.get("ports") for s in studio)


def test_no_sqlite_vec_dependency():
    dependencies = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    assert not [d for d in dependencies if "sqlite-vec" in d or "sqlite_vec" in d]


def test_text_files_check_out_with_lf():
    # Git for Windows checks out CRLF by default, and the Docker build copies the working tree into Linux.
    assert "* text=auto eol=lf" in (ROOT / ".gitattributes").read_text().splitlines()
