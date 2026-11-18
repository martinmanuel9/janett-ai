"""The janett_ui package that `npm --prefix frontend run build` generates."""

import os
from pathlib import Path

import pytest

from janett_ai.core.agent.components import COMPONENT_LABELS

try:
    import janett_ui
except ModuleNotFoundError:
    janett_ui = None

ROOT = Path(__file__).resolve().parents[2]
BUILD_HINT = "Run `npm --prefix frontend run build` first."


@pytest.fixture
def ui():
    if janett_ui is None:
        pytest.fail(f"The janett_ui package isn't built. {BUILD_HINT}")
    return janett_ui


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


def test_components_import(ui):
    built = [
        ui.StepTimeline(id="t", className="mt-2", steps=STEPS, open_keys=["s2"]),
        ui.WorkflowCanvas(
            id="c",
            className="mt-2",
            nodes=NODES,
            edges=[["capture", "agent"], ["agent", "approval"]],
            active="approval",
            done=["capture", "agent"],
            selected=None,
        ),
        ui.ArchitectureCanvas(
            id="a",
            className="mt-2",
            active="rag",
            previous="monitoring",
            done=["monitoring"],
            failed=[],
            counts={"monitoring": "1 read"},
            selected=None,
        ),
        ui.NumberTicker(id="n", className="text-2xl", value=0.75, suffix=" %", decimals=1),
        ui.NumberTicker(id="n2", value=None),
        ui.BorderBeam(id="b", className="p-4", children="Controls", active=True),
        ui.ShimmerButton(id="s", className="w-40", children="Run agent", n_clicks=0, disabled=False),
        ui.Stepper(
            id="st",
            className="mt-4",
            steps=[{"id": "capture", "label": "Capture"}, {"id": "mode", "label": "Mode"}],
            active="mode",
            done=["capture"],
        ),
        ui.BentoGrid(
            id="g",
            className="md:grid-cols-3",
            children=[
                ui.BentoCard(
                    name="Skills", description="Briefs.", href="/skills", cta="Open", className="md:col-span-2"
                ),
                ui.BentoCard(id="c1", name="Length", eyebrow="UC1.4", children="Try it"),
            ],
        ),
    ]
    assert [type(c).__name__ for c in built] == [
        "StepTimeline",
        "WorkflowCanvas",
        "ArchitectureCanvas",
        "NumberTicker",
        "NumberTicker",
        "BorderBeam",
        "ShimmerButton",
        "Stepper",
        "BentoGrid",
    ]
    assert all(c._namespace == "janett_ui" for c in built)


def test_architecture_canvas_labels_match_the_components():
    # The canvas draws the components with the same names that the API and the step list use.
    source = (ROOT / "frontend/src/lib/components/ArchitectureCanvas.tsx").read_text(encoding="utf-8")
    for component, label in COMPONENT_LABELS.items():
        assert f'{component}: "{label}"' in source, component


def test_unknown_prop_fails_validation(ui):
    with pytest.raises(TypeError):
        ui.StepTimeline(id="t", steps=[], not_a_prop=1)


def test_bundle_served(ui):
    base = Path(ui.__file__).parent
    served = [d for d in ui._js_dist if not d.get("dynamic")]
    assert served
    for dist in served:
        assert dist["namespace"] == "janett_ui"
        assert os.path.isfile(base / dist["relative_package_path"])


def test_css_built():
    css = ROOT / "src/janett_ai/ui/assets/janett.css"
    assert css.is_file(), f"{css} is missing. {BUILD_HINT}"
    text = css.read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in text
    # The fonts are bundled next to the CSS, never fetched from a CDN.
    assert "fonts.googleapis" not in text
    assert (css.parent / "files/inter-latin-400-normal.woff2").is_file()
