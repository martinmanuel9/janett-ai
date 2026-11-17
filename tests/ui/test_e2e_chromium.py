"""The browser tests' Chromium lookup, which runs without a browser."""

import pytest

from tests.e2e.conftest import chromium_path


def test_prefers_playwrights_own_chromium(tmp_path):
    bundled, custom = tmp_path / "bundled", tmp_path / "custom"
    bundled.touch()
    custom.touch()
    assert chromium_path(str(bundled), {"JANETT_CHROMIUM": str(custom)}) == str(bundled)


def test_falls_back_to_janett_chromium(tmp_path):
    custom = tmp_path / "custom"
    custom.touch()
    assert chromium_path(str(tmp_path / "missing"), {"JANETT_CHROMIUM": str(custom)}) == str(custom)


def test_fails_clearly_without_any_chromium(tmp_path):
    with pytest.raises(pytest.fail.Exception, match="JANETT_CHROMIUM isn't set"):
        chromium_path(str(tmp_path / "missing"), {})
    with pytest.raises(pytest.fail.Exception, match="playwright install chromium"):
        chromium_path(str(tmp_path / "missing"), {"JANETT_CHROMIUM": str(tmp_path / "gone")})
