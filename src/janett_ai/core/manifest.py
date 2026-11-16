"""Read the manifest of requirements that JANETT already covers."""

import json
from pathlib import Path

from janett_ai.core.requirements import load_requirements


def load_manifest(path: Path | None) -> set[str]:
    """Returns the covered requirement IDs from `{"covered": [...]}`.

    A missing path or file gives an empty set. An unknown ID raises `ValueError`.
    """
    if path is None or not Path(path).exists():
        return set()
    covered = set(json.loads(Path(path).read_text(encoding="utf-8")).get("covered", []))
    unknown = covered - {r.id for r in load_requirements()}
    if unknown:
        raise ValueError(f"unknown requirement IDs in manifest: {', '.join(sorted(unknown))}")
    return covered
