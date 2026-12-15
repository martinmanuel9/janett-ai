"""scripts/install.sh, run as a Mac with stand-ins for the system's tools. A real install is a manual step."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Real tools that the script uses. Everything else on the path is a stand-in, so nothing is installed.
REAL = [
    "awk",
    "bash",
    "cat",
    "dirname",
    "env",
    "grep",
    "id",
    "mkdir",
    "mktemp",
    "mv",
    "od",
    "rm",
    "sed",
    "sh",
    "sleep",
    "tail",
    "tr",
]
LOG = 'echo "$(basename "$0") $*" >> "$CALLS"\n'
GB = 1024**3


@pytest.fixture
def repo(tmp_path):
    for name in ("compose.yaml", ".env.example"):
        shutil.copy(ROOT / name, tmp_path / name)
    (tmp_path / "bin").mkdir()
    for name in [*REAL, "basename"]:
        (tmp_path / "bin" / name).symlink_to(shutil.which(name))
    stub(tmp_path, "uname", "echo Darwin")
    stub(tmp_path, "sw_vers", "echo 15.2")
    for name in ("curl", "docker", "ollama", "sudo", "open"):
        stub(tmp_path, name, LOG)
    return tmp_path


def stub(repo, name, body):
    path = repo / "bin" / name
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


def install(repo, *args, memory=16):
    stub(repo, "sysctl", f"echo {memory * GB}")
    calls = repo / "calls"
    calls.unlink(missing_ok=True)
    result = subprocess.run(
        ["bash", str(ROOT / "scripts" / "install.sh"), *args],
        check=False,
        cwd=repo,
        env={"PATH": str(repo / "bin"), "CALLS": str(calls), "HOME": str(repo)},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
    )
    return result, calls.read_text() if calls.exists() else ""


def env(repo):
    lines = (repo / ".env").read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


@pytest.mark.parametrize(
    ("memory", "model", "pulled"),
    [(64, "ornith-1.5:35b-32k", True), (16, "ornith-1.5:9b", False)],
)
def test_memory_picks_the_tier(repo, memory, model, pulled):
    result, calls = install(repo, "--yes", memory=memory)
    assert result.returncode == 0, result.stderr
    assert env(repo)["JANETT_LLM_MODEL"] == model
    assert ("ollama pull ornith-1.5:35b" in calls) is pulled
    assert "ollama pull ornith-1.5:9b" in calls
    assert "docker compose up -d --build --wait" in calls


def test_demo_needs_no_ollama(repo):
    (repo / "bin" / "ollama").unlink()
    result, calls = install(repo, "--yes", memory=8)
    assert result.returncode == 0, result.stderr
    assert env(repo)["JANETT_SCRIPTED_MODEL"] == "1"
    assert env(repo)["JANETT_EMBED_MODEL"] == "hash"
    assert "curl" not in calls


def test_env_is_private_complete_and_in_order(repo):
    install(repo, "--tier", "small", "--no-start")
    assert (repo / ".env").stat().st_mode & 0o077 == 0
    values = env(repo)
    assert len(values["JANETT_API_KEY"]) == len(values["JANETT_DB_PASSWORD"]) == 64
    assert values["JANETT_API_KEY"] != values["JANETT_DB_PASSWORD"]
    example = [line.split("=")[0] for line in (repo / ".env.example").read_text().splitlines()]
    assert [line.split("=")[0] for line in (repo / ".env").read_text().splitlines()] == example


def test_rerun_keeps_env_and_tier(repo):
    install(repo, "--tier", "small", "--no-start")
    before = (repo / ".env").read_text()
    result, _ = install(repo, "--no-start", memory=64)
    assert result.returncode == 0, result.stderr
    assert (repo / ".env").read_text() == before


def test_changing_tier_keeps_secrets(repo):
    install(repo, "--tier", "demo", "--no-start")
    before = env(repo)
    install(repo, "--tier", "small", "--no-start")
    changed = {key for key, value in env(repo).items() if value != before[key]}
    assert changed == {"JANETT_LLM_MODEL", "JANETT_SCRIPTED_MODEL", "JANETT_EMBED_MODEL"}


def test_nothing_is_installed_without_an_answer(repo):
    if os.path.exists("/Applications/Docker.app"):
        pytest.skip("Docker Desktop is installed on this Mac")
    (repo / "bin" / "docker").unlink()
    result, calls = install(repo, "--tier", "small")
    assert result.returncode == 1
    assert "--yes" in result.stderr
    assert calls == ""
    assert not (repo / ".env").exists()


@pytest.mark.parametrize("signed", [True, False])
def test_docker_desktop_installs_only_when_docker_signed_it(repo, signed):
    if os.path.exists("/Applications/Docker.app"):
        pytest.skip("Docker Desktop is installed on this Mac")
    (repo / "bin" / "docker").unlink()
    stub(repo, "codesign", LOG + f"exit {0 if signed else 1}")
    result, calls = install(repo, "--tier", "demo", "--yes")
    assert "9BNSXJN65R" in calls
    assert ("Contents/MacOS/install" in calls) is signed
    assert "sudo hdiutil detach" in calls
    assert "/Volumes/" not in calls
    assert ("isn't signed by Docker" in result.stderr) is not signed


def test_unreachable_ollama_is_an_error(repo):
    stub(repo, "docker", LOG + '[ "$2" != exec ]')
    result, _ = install(repo, "--tier", "small")
    assert result.returncode == 1
    assert "can't reach Ollama" in result.stderr


def test_bad_tier_is_refused(repo):
    result, calls = install(repo, "--tier", "huge")
    assert result.returncode == 2
    assert calls == ""
