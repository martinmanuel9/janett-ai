"""The Captures page's views: pure functions from API captures to Dash components.

`janett_ai.ui.pages.captures` lays the page out and wires the callbacks.
"""

import re

from dash import dcc, html

from janett_ai.ui.common import CARD, SECTION_HINT, SECTION_TITLE
from janett_ai.ui.pages.ai_views import empty_note
from janett_ai.ui.pages.new_check import FAULTS, IPV6_FAULTS

NO_CAPTURES = "No captures yet. Upload a capture or generate a demo capture."
HELLO_PREFIX = "Hello world: "
GENERATED_PREFIX = "generated-seed"

_CHIP = "inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium"
_NEUTRAL = "border-line bg-raised text-fg"
_FAULT = "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300"
_LINK = (
    "inline-flex items-center rounded-lg border border-line bg-surface px-2.5 py-1 text-xs font-medium text-fg"
    " transition-colors hover:bg-raised focus-visible:outline-2 focus-visible:outline-violet-500"
)
_PROTOCOL_NAMES = {"dis": "DIS", "ipv6": "IPv6"}
_FORMAT_NAMES = {"pcap": "pcap", "csv": "CSV"}
_USE_CASE_ID = re.compile(r"^(UC|IP)\d")
# Each capture opens three screens, and each reads `?capture=` to preselect it.
_LINKS = (("Manual review", "/manual"), ("AI analysis", "/ai"), ("Compare", "/compare"))


def split_name(name: str) -> tuple[str, str, list[str]]:
    """Reads a capture name into `(kind, title, fault keys)`.

    `kind` is "hello", "generated", or "uploaded". A hello world's title is its requirement ID and title. A generated
    capture's name lists its planted faults after the seed, so those come back as keys of `new_check.FAULTS`.
    """
    if name.startswith(HELLO_PREFIX):
        return "hello", name[len(HELLO_PREFIX) :], []
    if name.startswith(GENERATED_PREFIX):
        seed, *faults = name[len(GENERATED_PREFIX) :].split("-")
        return "generated", f"Generated capture, seed {seed}", [f for f in faults if f]
    return "uploaded", name, []


def format_size(size: int | None) -> str:
    """Formats a byte count as B, KB, or MB."""
    if size is None:
        return ""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def _chip(text: str, classes: str = _NEUTRAL, title: str | None = None, mono: bool = False) -> html.Span:
    return html.Span(text, className=f"{_CHIP} {classes}" + (" font-mono" if mono else ""), title=title)


def _packets(count: int | None) -> str:
    if count is None:
        return ""
    return f"{count} packet" if count == 1 else f"{count} packets"


def capture_card(capture: dict) -> html.Div:
    """Shows one capture: its name, its protocol, its planted faults or labels as chips, its packet count and
    format, when it was made, and links to the screens that use it."""
    kind, title, faults = split_name(capture["name"])
    faults = capture.get("fault_kinds") or faults
    protocol = capture.get("protocol") or "dis"
    chips = [_chip(_PROTOCOL_NAMES.get(protocol, protocol), title="The protocol of the capture's packets")]
    if kind == "hello" and _USE_CASE_ID.match(title):
        use_case, _, title = title.partition(" ")
        chips.append(_chip(use_case, title="The requirement this hello world shows", mono=True))
    elif kind == "hello":
        title = title[:1].upper() + title[1:]
    names = {**FAULTS, **IPV6_FAULTS}
    chips.extend(_chip(names.get(f, f), _FAULT, title="A fault planted in this capture") for f in faults)
    if capture.get("labeled"):
        chips.append(_chip("Labeled", _FAULT, title="The CSV's compliance labels are the ground truth"))
    elif capture.get("has_planted") and not faults:
        chips.append(_chip("Has planted faults", _FAULT, title="Scoring compares findings with these faults"))
    elif not capture.get("has_planted"):
        chips.append(_chip("No ground truth", title="Nothing is planted, so scores aren't available"))
    fmt = capture.get("format")
    meta = [
        f"Capture {capture['id']}",
        _packets(capture.get("packets")),
        _FORMAT_NAMES.get(fmt, fmt or ""),
        capture.get("created") or "",
        format_size(capture.get("size")),
    ]
    return html.Div(
        [
            html.Div(
                [
                    html.Div(
                        [
                            html.P(title, className="capture-name truncate text-sm font-semibold text-fg"),
                            html.P(
                                " · ".join(m for m in meta if m),
                                className="mt-0.5 font-mono text-xs text-muted",
                            ),
                        ],
                        className="min-w-0",
                    ),
                ],
                className="flex items-start justify-between gap-3",
            ),
            html.Div(chips, className="mt-3 flex flex-wrap gap-1.5"),
            html.Div(
                [dcc.Link(label, href=f"{path}?capture={capture['id']}", className=_LINK) for label, path in _LINKS],
                className="mt-3 flex flex-wrap gap-2",
            ),
        ],
        className="capture-card rounded-lg border border-line bg-surface px-4 py-3.5",
    )


def _group(title: str, hint: str, cards: list) -> html.Section:
    return html.Section(
        [
            html.H2(title, className=SECTION_TITLE),
            html.P(hint, className=SECTION_HINT),
            html.Div(cards, className="mt-4 grid gap-3 md:grid-cols-2"),
        ],
        className=f"{CARD} p-5",
    )


def captures_view(captures: list[dict]) -> html.Div:
    """Groups the captures into hello worlds, generated captures, and uploads, newest first in each."""
    if not captures:
        return html.Div(empty_note(NO_CAPTURES))
    groups: dict[str, list[dict]] = {"hello": [], "generated": [], "uploaded": []}
    for c in sorted(captures, key=lambda c: c["id"], reverse=True):
        groups[split_name(c["name"])[0]].append(c)
    meta = {
        "hello": ("Hello world captures", "One small capture per requirement, with a fault planted for you to find."),
        "generated": ("Generated captures", "Demo captures that you made with the faults you chose."),
        "uploaded": ("Uploaded captures", "Recordings that you uploaded. Only a labeled CSV has ground truth."),
    }
    sections = [_group(*meta[k], [capture_card(c) for c in groups[k]]) for k in meta if groups[k]]
    return html.Div(sections, className="flex flex-col gap-4")
