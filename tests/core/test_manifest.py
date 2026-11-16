import json

import pytest

from janett_ai.core.manifest import load_manifest


def test_manifest(tmp_path):
    ok = tmp_path / "ok.json"
    ok.write_text(json.dumps({"covered": ["UC1.4"]}))
    assert load_manifest(ok) == {"UC1.4"}
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"covered": ["UC9.9"]}))
    with pytest.raises(ValueError, match="UC9.9"):
        load_manifest(bad)
    assert load_manifest(None) == set()
    assert load_manifest(tmp_path / "missing.json") == set()
