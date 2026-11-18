"""The export script's static properties. The end-to-end run needs both stacks, so it is a manual step."""

import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parent.parent / "scripts" / "import-standard-requirements.sh"


def test_script_parses():
    subprocess.run(["bash", "-n", str(SCRIPT)], check=True)


def test_script_is_strict_and_snapshotted():
    text = SCRIPT.read_text()
    assert "set -euo pipefail" in text
    assert "ON_ERROR_STOP=1" in text
    assert "repeatable read" in text
    assert "set -x" not in text
