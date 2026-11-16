"""The janett_ui package that `npm --prefix frontend run build` generates."""

import os
from pathlib import Path

import pytest

import janett_ui

ROOT = Path(__file__).resolve().parents[2]

STEPS = [
    {
        "key": "s1",
        "kind": "model",
        "headline": "The agent reads the use case",
        "actor": "ai",
        "reasoning": "Start with the header checks.",
        "evidence": [],
        "raw": None,
    },
    {
        "key": "s2",
        "kind": "tool",
        "headline": "Code counts 12 packets",
        "actor": "code",
        "reasoning": None,
        "evidence": [{"label": "PDU type", "value": "1"}],
        "raw": '{"rows": 12}',
    },
    {
        "key": "s3",
        "kind": "error",
        "headline": "The tool call failed",
        "actor": None,
        "reasoning": None,
        "evidence": [],
        "raw": "boom",
    },
]

NODES = [
    {"id": "capture", "label": "Capture", "actor": "data"},
    {"id": "agent", "label": "Agent", "actor": "ai"},
    {"id": "approval", "label": "Your approval", "actor": "human"},
]


def test_components_import():
    built = [
        janett_ui.StepTimeline(id="t", className="mt-2", steps=STEPS, open_keys=["s2"]),
        janett_ui.WorkflowCanvas(
            id="c",
            className="mt-2",
            nodes=NODES,
            edges=[["capture", "agent"], ["agent", "approval"]],
            active="approval",
            done=["capture", "agent"],
            selected=None,
        ),
        janett_ui.NumberTicker(id="n", className="text-2xl", value=0.75, suffix=" %", decimals=1),
        janett_ui.NumberTicker(id="n2", value=None),
        janett_ui.BorderBeam(id="b", className="p-4", children="Controls", active=True),
        janett_ui.ShimmerButton(id="s", className="w-40", children="Run agent", n_clicks=0, disabled=False),
    ]
    assert [type(c).__name__ for c in built] == [
        "StepTimeline",
        "WorkflowCanvas",
        "NumberTicker",
        "NumberTicker",
        "BorderBeam",
        "ShimmerButton",
    ]
    assert all(c._namespace == "janett_ui" for c in built)


def test_unknown_prop_fails_validation():
    with pytest.raises(TypeError):
        janett_ui.StepTimeline(id="t", steps=[], not_a_prop=1)


def test_bundle_served():
    base = Path(janett_ui.__file__).parent
    served = [d for d in janett_ui._js_dist if not d.get("dynamic")]
    assert served
    for dist in served:
        assert dist["namespace"] == "janett_ui"
        assert os.path.isfile(base / dist["relative_package_path"])


def test_css_built():
    css = ROOT / "src/janett_ai/ui/assets/janett.css"
    assert css.is_file()
    text = css.read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in text
    # The fonts are bundled next to the CSS, never fetched from a CDN.
    assert "fonts.googleapis" not in text
    assert (css.parent / "files/inter-latin-400-normal.woff2").is_file()
