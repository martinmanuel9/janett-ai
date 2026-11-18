"""The New check wizard: a guided path through one check, from a capture to the comparison.

The `/new` page hosts the first three steps: **Capture**, **Requirement (use case)**, and **Mode**. **Capture** asks for the
protocol first, DIS or IPv6, and the captures and requirements that follow are that protocol's. The later steps open the
existing pages in guided mode: **Run** opens Manual review, AI Enabler, or both in turn; **Review** stays on the
agent run; and **Compare** opens Compare. A banner in the shell shows the wizard's progress on those pages, with
**Back** and **Next step**.

The state machine and the banner live in `janett_ai.ui.wizard`.
"""

from concurrent.futures import ThreadPoolExecutor

from dash import ALL, Input, Output, State, ctx, dcc, html, no_update

from janett_ai.ui import narrate
from janett_ai.ui.client import ApiClient, ApiError
from janett_ai.ui.common import (
    BUTTON,
    BUTTON_PRIMARY,
    CARD,
    LABEL,
    SECTION_HINT,
    SECTION_TITLE,
    _guarded,
    error_alert,
    icon,
    query_int,
)
from janett_ai.ui.pages.ai_views import empty_note
from janett_ai.ui.pages.knowledge_views import related_strip
from janett_ai.ui.wizard import (
    HIDDEN,
    MODES,
    ON_NEW,
    can_advance,
    done_steps,
    go_to,
    new_state,
    next_step,
    prev_step,
    stepper_props,
    stepper_steps,
    url_for,
)
from janett_ui import Stepper

PROTOCOLS = {
    "dis": ("DIS", "Distributed Interactive Simulation traffic, checked against the DIS standard's requirements."),
    "ipv6": ("IPv6", "IPv6 headers and addresses, checked against RFC 8200 and RFC 4291."),
}
SOURCES = {
    "hello": ("Hello world", "A small capture with one planted fault for the requirement you pick next. Recommended."),
    "existing": ("Existing capture", "A capture you uploaded or generated earlier."),
    "generate": ("Generate a capture", "A new DIS demo capture with the faults you choose."),
}

# The faults the generator can plant, with plain names.
FAULTS = {
    "wrong_version": "Wrong protocol version",
    "version_flip": "Protocol version changes mid-stream",
    "exercise_zero": "Exercise ID of zero",
    "family_mismatch": "PDU type and family disagree",
    "bad_length": "Wrong declared length",
    "lvc_inconsistent": "Inconsistent LVC status",
    "duplicate_site_app": "Duplicate site and application",
    "duplicate_entity": "Duplicate entity ID",
}
# The faults that the IPv6 hello worlds plant, with plain names.
IPV6_FAULTS = {
    "version_not_6": "IP version isn't 6",
    "field_overflow": "Header field out of range",
    "multicast_source": "Multicast source address",
    "payload_length_mismatch": "Wrong payload length",
    "next_header_mismatch": "Next header doesn't match the payload",
}

NO_HELLO_WORLD = "No hello world yet"
LABELED_NOTE_CLASS = "mb-4 rounded-lg border border-line bg-raised/40 px-4 py-3 text-sm text-fg"
LABELED_USECASE_NOTE = (
    "This capture is labeled, and its score counts every packet labeled noncompliant. " + narrate.LABELS_SCOPE
)
NO_SKILL = "No approved skill yet, so the agent can't run on it."
GENERATE_FIRST = "Choose at least one fault, and then select Generate capture."


# Pure helpers for /new


def protocol_of(item: dict | None) -> str:
    """Returns the protocol of a capture or a requirement from the API. One without a protocol is DIS."""
    return (item or {}).get("protocol") or "dis"


def choose(state: dict, kind: str, value) -> dict:
    """Returns the state after a choice on `/new`: a `protocol`, a capture `source`, a `capture`, a `usecase`, or a
    `mode`.

    A new protocol drops the capture and the requirement, since they belong to the old one. Only DIS captures can be
    generated, so an IPv6 check that was set to generate one starts from a hello world instead.
    """
    if kind == "protocol":
        if value == state.get("protocol"):
            return state
        source = "hello" if state.get("source") == "generate" and value == "ipv6" else state.get("source")
        return {
            **state,
            "protocol": value,
            "source": source,
            "capture_id": None,
            "requirement_id": None,
            "hello_for": None,
        }
    if kind == "source":
        return {**state, "source": value, "capture_id": None, "hello_for": None}
    if kind == "capture":
        return {**state, "source": "existing", "capture_id": value, "hello_for": None}
    if kind == "usecase":
        state = {**state, "requirement_id": value}
        if state.get("source") == "hello" and state.get("hello_for") != value:
            state = {**state, "capture_id": None, "hello_for": None}
        return state
    if kind == "mode":
        return {**state, "mode": value}
    return state


def covering_skill(skills: list[dict], requirement_id: str) -> dict | None:
    """Returns the newest approved skill version that covers a requirement, or None."""
    approved = [
        s
        for s in skills
        if s.get("status") == "approved" and requirement_id in (s.get("skill") or {}).get("covers", [])
    ]
    return max(approved, key=lambda s: s["version"], default=None)


# The /new page's actions


def _with_capture(client: ApiClient, data: dict, capture_id: int, protocol: str = "dis") -> dict:
    """Reloads the captures after one is made, since the create calls return no name.

    If the reload fails, the new capture is listed under its ID, so the summary still shows it.
    """
    captures, alert = _guarded(client.captures)
    if alert is not None or not any(c["id"] == capture_id for c in captures):
        made = {"id": capture_id, "name": f"Capture {capture_id}", "protocol": protocol}
        captures = [made, *data.get("captures", [])]
    return {**data, "captures": captures}


def update(
    client: ApiClient, state: dict, data: dict, trigger, value, faults: list[str] | None, picked: int | None = None
):
    """Applies one action on `/new`. Returns `(state, data, alert, wizard, href)`; unchanged parts are `no_update`.

    `trigger` is the triggering component's ID and `value` its new value; `picked` is the capture dropdown's
    value. **Next** on **Requirement (use case)** creates the hello world when that's the source. **Next** on **Mode** starts
    the guided run: it saves the state to the shell's `wizard` store and opens the run's page.
    """
    unchanged = (no_update,) * 5
    kind = trigger.get("type") if isinstance(trigger, dict) else trigger
    if kind == "new-stepper":
        if value == state["step"] or value not in done_steps(state):
            return unchanged
        return go_to(state, value), no_update, no_update, no_update, no_update
    if kind == "new-back":
        return prev_step(state), no_update, no_update, no_update, no_update
    if kind == "new-protocol":
        return choose(state, "protocol", trigger["protocol"]), no_update, no_update, no_update, no_update
    if kind == "new-source":
        state = choose(state, "source", trigger["source"])
        if trigger["source"] == "existing" and picked is not None:
            state = choose(state, "capture", picked)
        return state, no_update, no_update, no_update, no_update
    if kind == "new-usecase":
        return choose(state, "usecase", trigger["req"]), no_update, no_update, no_update, no_update
    if kind == "new-mode":
        return choose(state, "mode", trigger["mode"]), no_update, no_update, no_update, no_update
    if kind == "new-capture":
        if value is None:
            return unchanged
        return choose(state, "capture", value), no_update, no_update, no_update, no_update
    if kind == "new-generate":
        if not faults:
            return no_update, no_update, error_alert(GENERATE_FIRST), no_update, no_update
        capture, alert = _guarded(lambda: client.generate(list(faults)))
        if alert:
            return no_update, no_update, alert, no_update, no_update
        data = _with_capture(client, data, capture["id"])
        return {**state, "source": "generate", "capture_id": capture["id"]}, data, None, no_update, no_update
    if kind != "new-next" or not can_advance(state, state["step"]):
        return unchanged
    if state["step"] == "usecase" and state.get("source") == "hello" and not state.get("capture_id"):
        capture, alert = _guarded(lambda: client.hello_world(state["requirement_id"]))
        if alert:
            return no_update, no_update, alert, no_update, no_update
        data = _with_capture(client, data, capture["id"], state.get("protocol") or "dis")
        state = {**state, "capture_id": capture["id"], "hello_for": state["requirement_id"]}
        return next_step(state), data, None, no_update, no_update
    following = next_step(state)
    if following["step"] in ON_NEW:
        return following, no_update, no_update, no_update, no_update
    started = {**following, "run_id": None, "run_status": None, "run_error": None, "review_id": None}
    return no_update, no_update, None, started, url_for(started)


def respond(client: ApiClient, trigger, value, state: dict, data: dict, faults: list[str] | None, picked):
    """Returns the `/new` update callback's nine outputs for one event.

    The first output, `new-state`, always carries the state, even an unchanged one. The callback's `running=`
    turns **Next** back on when it ends, so the render callback must run to turn it off again when it should be.
    """
    is_button = trigger not in ("new-stepper", "new-capture")
    if trigger is None or (is_button and not value):
        return state, *(no_update,) * 8
    new, new_data, alert, wizard, href = update(client, state, data, trigger, value, faults, picked)
    shown = state if new is no_update else new
    # The capture picker lists the protocol's captures: it changes with a new capture or a new protocol.
    options = no_update
    if new_data is not no_update or shown.get("protocol") != state.get("protocol"):
        captures = (data if new_data is no_update else new_data).get("captures", [])
        options = capture_options(captures, shown.get("protocol"))
    return shown, new_data, alert, wizard, href, options, *stepper_props(shown)


# Views

_CHOICE = (
    "flex h-full w-full flex-col items-start gap-1 rounded-xl border bg-surface p-4 text-left shadow-sm"
    " shadow-black/5 transition-colors focus-visible:outline-2 focus-visible:outline-offset-2"
    " focus-visible:outline-violet-500 disabled:cursor-not-allowed disabled:opacity-50"
)
CHOICE_IDLE = _CHOICE + " border-line hover:border-violet-500/50 enabled:hover:bg-raised"
CHOICE_ON = _CHOICE + " border-violet-500 bg-violet-500/5 ring-2 ring-violet-500/30"


def _choice_button(ident: dict, title: str, text: str, extra: list | None = None) -> html.Button:
    return html.Button(
        [
            html.Span(title, className="text-sm font-semibold text-fg"),
            html.Span(text, className="text-sm text-muted"),
            *(extra or []),
        ],
        id=ident,
        n_clicks=0,
        className=CHOICE_IDLE,
    )


def _panel(ident: str, title: str, hint: str, body: list) -> html.Section:
    return html.Section(
        [
            html.H2(title, className=SECTION_TITLE),
            html.P(hint, className=SECTION_HINT),
            html.Div(body, className="mt-4"),
        ],
        id=ident,
        className=HIDDEN,
    )


def _capture_panel(captures: list[dict], protocol: str) -> html.Section:
    faults = dcc.Checklist(
        id="new-faults",
        options=[{"label": " " + label, "value": key} for key, label in FAULTS.items()],
        value=[],
        className="jn-switch grid gap-2 text-sm text-fg sm:grid-cols-2",
    )
    return _panel(
        "new-panel-capture",
        "Choose a protocol and a capture",
        "A capture is a recording of network traffic. Pick its protocol first, then where the capture comes from."
        " Start from a hello world if you're new.",
        [
            html.Div(
                [_choice_button({"type": "new-protocol", "protocol": key}, *PROTOCOLS[key]) for key in PROTOCOLS],
                className="mb-5 grid gap-3 md:grid-cols-2",
            ),
            html.Div(
                [_choice_button({"type": "new-source", "source": key}, *SOURCES[key]) for key in SOURCES],
                className="grid gap-3 md:grid-cols-3",
            ),
            html.Div(
                [
                    html.Label("Capture", className=LABEL, htmlFor="new-capture"),
                    dcc.Dropdown(
                        id="new-capture",
                        options=capture_options(captures, protocol),
                        placeholder="Select a capture",
                        className="jn-dropdown",
                    ),
                ],
                id="new-existing",
                className=HIDDEN,
            ),
            html.Div(
                [
                    html.P("Faults to plant", className=LABEL),
                    faults,
                    html.Button("Generate capture", id="new-generate", n_clicks=0, className=BUTTON_PRIMARY + " mt-4"),
                ],
                id="new-generate-box",
                className=HIDDEN,
            ),
        ],
    )


def capture_options(captures: list[dict], protocol: str | None = None) -> list[dict]:
    """Lists the captures for the capture picker; with `protocol`, only that protocol's captures."""
    return [
        {"label": f"{c['id']}: {c['name']}", "value": c["id"]}
        for c in captures
        if protocol is None or protocol_of(c) == protocol
    ]


def _usecase_panel(requirements: list[dict], skills: list[dict]) -> html.Section:
    cards = []
    for r in requirements:
        skill = covering_skill(skills, r["id"])
        skill_line = (
            html.Span(
                [icon("skills", "size-3.5"), f"Skill: {skill['name']} v{skill['version']}"],
                className="mt-2 inline-flex items-center gap-1.5 font-mono text-xs text-violet-700"
                " dark:text-violet-300",
            )
            if skill
            else html.Span(NO_SKILL, className="mt-2 text-xs text-muted")
        )
        badge = (
            []
            if r.get("hello_world")
            else [
                html.Span(
                    NO_HELLO_WORLD,
                    className="mt-1 rounded-full border border-line px-2 py-0.5 text-xs text-muted",
                )
            ]
        )
        # Filled after the page renders, so a slow or failing API leaves the card as it was. The standard
        # requirements are DIS requirements, so an IPv6 card has no related section.
        related = [html.Span(id={"type": "new-related", "req": r["id"]})] if protocol_of(r) == "dis" else []
        cards.append(
            html.Button(
                [
                    html.Span(
                        r["id"], className="font-mono text-xs font-semibold text-violet-700 dark:text-violet-300"
                    ),
                    html.Span(r["title"], className="text-sm font-semibold text-fg"),
                    html.Span(r["text"], className="text-sm text-muted"),
                    skill_line,
                    *badge,
                    *related,
                ],
                id={"type": "new-usecase", "req": r["id"]},
                n_clicks=0,
                className=CHOICE_IDLE,
            )
        )
    body = (
        html.Div(cards, className="grid gap-3 md:grid-cols-2 xl:grid-cols-3")
        if cards
        else empty_note("No requirements to check yet.")
    )
    # A labeled capture scores against every IPv6 check, so say so before the person picks one.
    labeled_note = html.P(
        LABELED_USECASE_NOTE,
        id="new-labeled-note",
        className=HIDDEN,
    )
    return _panel(
        "new-panel-usecase",
        "Choose a requirement (use case)",
        "A requirement (use case) is one rule from the DIS standard or the IPv6 RFCs, such as UC1.1. The capture is"
        " the traffic you check; the requirement is what you check it against. Each card names the skill that"
        " briefs the agent on it.",
        [labeled_note, body],
    )


def _mode_panel() -> html.Section:
    return _panel(
        "new-panel-mode",
        "Choose how to check",
        "Check by hand, let the agent check, or do both and compare.",
        [
            html.Div(
                [_choice_button({"type": "new-mode", "mode": key}, *MODES[key]) for key in MODES],
                className="grid gap-3 md:grid-cols-3",
            )
        ],
    )


def _fact(label: str, value: str) -> html.Div:
    return html.Div(
        [
            html.Dt(label, className="text-xs font-medium text-muted"),
            html.Dd(value, className="mt-0.5 text-sm font-medium break-words text-fg"),
        ]
    )


def summary(state: dict, data: dict) -> html.Dl:
    """Shows the choices so far: capture, requirement, and mode."""
    captures = data.get("captures", [])
    found = next((c for c in captures if c["id"] == state.get("capture_id")), None)
    if found:
        capture_text = f"{found['id']}: {found['name']}"
    elif state.get("capture_id"):
        capture_text = f"No capture {state['capture_id']}"
    elif state.get("source") == "hello":
        capture_text = "A hello world for the requirement"
    else:
        capture_text = "Not chosen"
    req = next((r for r in data.get("requirements", []) if r["id"] == state.get("requirement_id")), None)
    if req:
        usecase_text = f"{req['id']}  {req['title']}"
    elif state.get("requirement_id"):
        usecase_text = f"No requirement {state['requirement_id']}"
    else:
        usecase_text = "Not chosen"
    mode = MODES.get(state.get("mode") or "")
    return html.Dl(
        [
            _fact("Protocol", PROTOCOLS[state.get("protocol") or "dis"][0]),
            _fact("Capture", capture_text),
            _fact("Requirement (use case)", usecase_text),
            _fact("Mode", mode[0] if mode else "Not chosen"),
        ],
        className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4",
    )


def starting_protocol(protocol: str | None, capture: dict | None, requirement: dict | None) -> str:
    """Picks the protocol `/new` opens on: a preselected capture's, then a requirement's, then the query string's."""
    if capture is not None:
        return protocol_of(capture)
    if requirement is not None:
        return protocol_of(requirement)
    return "ipv6" if protocol == "ipv6" else "dis"


def layout(
    client: ApiClient,
    capture: str | None = None,
    usecase: str | None = None,
    mode: str | None = None,
    step: str | None = None,
    source: str | None = None,
    protocol: str | None = None,
    **_query,
) -> html.Div:
    """Builds `/new`. It reads `capture`, `usecase`, `mode`, `step`, `source`, and `protocol` from the query string.

    `source=hello` says that the capture is the requirement's hello world, as Home's **Try it** makes it. A preselected
    capture or requirement sets the protocol; otherwise `protocol=ipv6` does, as Home's **New check** sends it.
    """
    captures, capture_alert = _guarded(client.captures)
    requirements, requirement_alert = _guarded(client.requirements)
    skills, skill_alert = _guarded(client.skills)
    alerts = [a for a in (capture_alert, requirement_alert, skill_alert) if a is not None]
    reviewable = [r for r in requirements or [] if r.get("drafting") == "now"]
    capture_id = query_int(capture)
    found = next((c for c in captures or [] if c["id"] == capture_id), None)
    wanted = next((r for r in reviewable if r["id"] == usecase), None)
    state = new_state(capture_id, usecase or None, mode, step, source, starting_protocol(protocol, found, wanted))
    data = {"captures": captures or [], "requirements": reviewable}
    page = html.Div(
        [
            dcc.Location(id="new-url", refresh="callback-nav"),
            *alerts,
            html.Div(
                [
                    html.H1("New check", className="text-2xl font-semibold tracking-tight text-fg"),
                    html.P(
                        "Pick a capture, a requirement, and how to check it. The wizard then walks you through the"
                        " run, the agent's rules, and the comparison.",
                        className="mt-1 max-w-2xl text-sm text-muted",
                    ),
                ]
            ),
            html.Div(
                Stepper(
                    id="new-stepper",
                    steps=stepper_steps(state["mode"]),
                    active=state["step"],
                    done=done_steps(state),
                ),
                className=f"{CARD} px-4 py-5",
            ),
            html.Div(
                [
                    _capture_panel(data["captures"], state["protocol"]),
                    _usecase_panel(reviewable, skills or []),
                    _mode_panel(),
                ],
                className=f"{CARD} p-5",
            ),
            html.Section(
                [
                    html.H2("Your check", className=SECTION_TITLE),
                    html.Div(summary(state, data), id="new-summary", className="mt-4"),
                    html.Div(
                        [
                            html.Button(
                                [icon("arrow", "size-3.5 rotate-180"), "Back"],
                                id="new-back",
                                n_clicks=0,
                                className=BUTTON,
                            ),
                            html.Button(
                                ["Next", icon("arrow", "size-3.5")], id="new-next", n_clicks=0, className=BUTTON_PRIMARY
                            ),
                        ],
                        className="mt-5 flex items-center justify-end gap-3 border-t border-line pt-4",
                    ),
                ],
                className=f"{CARD} p-5",
            ),
            dcc.Interval(id="new-related-load", interval=100, max_intervals=1),
            dcc.Store(id="new-state", data=state),
            dcc.Store(id="new-data", data=data),
        ],
        className="flex flex-col gap-6",
    )
    # The page renders its first view itself: the render callback waits on the update callback, which returns
    # nothing when the page opens, so it wouldn't fire on its own.
    _apply_view(page, view(state, data, _choice_ids(page)))
    return page


def _walk(node):
    yield node
    children = getattr(node, "children", None)
    for child in children if isinstance(children, list | tuple) else [children]:
        if hasattr(child, "to_plotly_json"):
            yield from _walk(child)


def _choice_ids(page) -> dict:
    ids = [n.id for n in _walk(page) if isinstance(getattr(n, "id", None), dict)]
    kinds = (
        ("protocols", "new-protocol"),
        ("sources", "new-source"),
        ("usecases", "new-usecase"),
        ("modes", "new-mode"),
    )
    return {key: [i for i in ids if i.get("type") == kind] for key, kind in kinds}


def _apply_view(page, v: dict) -> None:
    """Sets the props that the render callback would set, so the page opens on the right step."""
    single = {
        "new-panel-capture": {"className": v["panels"][0]},
        "new-panel-usecase": {"className": v["panels"][1]},
        "new-panel-mode": {"className": v["panels"][2]},
        "new-existing": {"className": v["existing"]},
        "new-generate-box": {"className": v["generate"]},
        "new-next": {"children": v["next"], "disabled": v["next_off"]},
        "new-back": {"disabled": v["back_off"]},
    }
    lists = {
        "new-protocol": ("protocols", None),
        "new-source": ("sources", "sources_off"),
        "new-usecase": ("usecases", "usecases_off"),
        "new-mode": ("modes", None),
    }
    counters = dict.fromkeys(lists, 0)
    for node in _walk(page):
        ident = getattr(node, "id", None)
        if isinstance(ident, str) and ident in single:
            for prop, value in single[ident].items():
                setattr(node, prop, value)
        elif isinstance(ident, dict) and ident.get("type") in lists:
            kind = ident["type"]
            classes, off = lists[kind]
            node.className = v[classes][counters[kind]]
            if off:
                node.disabled = v[off][counters[kind]]
            counters[kind] += 1


def view(state: dict, data: dict, outputs: dict) -> dict:
    """Computes every prop the render callback sets, keyed by output name. `outputs` holds the pattern IDs."""
    step = state["step"]
    protocol = state.get("protocol") or "dis"
    hello_ok = {r["id"]: bool(r.get("hello_world")) for r in data.get("requirements", [])}
    # A requirement of the other protocol hides, so the cards are the chosen protocol's only.
    other = {r["id"] for r in data.get("requirements", []) if protocol_of(r) != protocol}
    on_mode = step == "mode"
    chosen = next((c for c in data.get("captures", []) if c["id"] == state.get("capture_id")), None)
    return {
        "labeled_note": LABELED_NOTE_CLASS if chosen and chosen.get("labeled") else HIDDEN,
        "steps": stepper_steps(state.get("mode")),
        "active": step,
        "done": done_steps(state),
        "panels": [HIDDEN if step != s else "" for s in ON_NEW],
        "protocols": [CHOICE_ON if i["protocol"] == protocol else CHOICE_IDLE for i in outputs.get("protocols", [])],
        "sources": [CHOICE_ON if i["source"] == state.get("source") else CHOICE_IDLE for i in outputs["sources"]],
        # The generator plants DIS faults only.
        "sources_off": [i["source"] == "generate" and protocol != "dis" for i in outputs["sources"]],
        "existing": "mt-5" if state.get("source") == "existing" else HIDDEN,
        "generate": "mt-5" if state.get("source") == "generate" else HIDDEN,
        "usecases": [
            HIDDEN if i["req"] in other else CHOICE_ON if i["req"] == state.get("requirement_id") else CHOICE_IDLE
            for i in outputs["usecases"]
        ],
        "usecases_off": [
            state.get("source") == "hello" and not hello_ok.get(i["req"], False) for i in outputs["usecases"]
        ],
        "modes": [CHOICE_ON if i["mode"] == state.get("mode") else CHOICE_IDLE for i in outputs["modes"]],
        "summary": summary(state, data),
        "next": ["Start" if on_mode else "Next", icon("arrow", "size-3.5")],
        "next_off": not can_advance(state, step),
        "back_off": step == "capture",
    }


# Wiring


RELATED_COUNT = 5


def related_for(client: ApiClient, requirement_ids: list[str]) -> list[list]:
    """Builds each requirement card's related-requirements strip. A card whose lookup fails shows nothing."""

    def one(requirement_id: str) -> list:
        try:
            return related_strip(client.related_requirements(requirement_id, RELATED_COUNT))
        except ApiError:
            return []

    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(one, requirement_ids))


def register(app, client: ApiClient) -> None:
    @app.callback(
        Output({"type": "new-related", "req": ALL}, "children"),
        Input("new-related-load", "n_intervals"),
        prevent_initial_call=True,
    )
    def new_related(_ticks):
        """Fills the cards' related standard requirements once, after the page has rendered."""
        return related_for(client, [o["id"]["req"] for o in ctx.outputs_list])

    # The stepper is both an input (a click on a done step) and an output (the current step), so the callback
    # that reads its clicks also sets it; a separate render callback would make a circular dependency.
    @app.callback(
        Output("new-state", "data"),
        Output("new-data", "data"),
        Output("alert", "children", allow_duplicate=True),
        Output("wizard", "data", allow_duplicate=True),
        Output("new-url", "href"),
        Output("new-capture", "options"),
        Output("new-stepper", "steps"),
        Output("new-stepper", "active"),
        Output("new-stepper", "done"),
        Input("new-next", "n_clicks"),
        Input("new-back", "n_clicks"),
        Input("new-stepper", "active"),
        Input({"type": "new-protocol", "protocol": ALL}, "n_clicks"),
        Input({"type": "new-source", "source": ALL}, "n_clicks"),
        Input({"type": "new-usecase", "req": ALL}, "n_clicks"),
        Input({"type": "new-mode", "mode": ALL}, "n_clicks"),
        Input("new-capture", "value"),
        Input("new-generate", "n_clicks"),
        State("new-state", "data"),
        State("new-data", "data"),
        State("new-faults", "value"),
        State("new-capture", "value"),
        # Turns Next and Generate off while the hello world or the capture is being made.
        running=[(Output("new-next", "disabled"), True, False), (Output("new-generate", "disabled"), True, False)],
        prevent_initial_call=True,
    )
    def new_update(*args):
        state, data, faults, picked = args[-4:]
        value = ctx.triggered[0]["value"] if ctx.triggered else None
        return respond(client, ctx.triggered_id, value, state, data, faults, picked)

    @app.callback(
        Output("new-panel-capture", "className"),
        Output("new-panel-usecase", "className"),
        Output("new-panel-mode", "className"),
        Output({"type": "new-protocol", "protocol": ALL}, "className"),
        Output({"type": "new-source", "source": ALL}, "className"),
        Output({"type": "new-source", "source": ALL}, "disabled"),
        Output("new-existing", "className"),
        Output("new-generate-box", "className"),
        Output({"type": "new-usecase", "req": ALL}, "className"),
        Output({"type": "new-usecase", "req": ALL}, "disabled"),
        Output({"type": "new-mode", "mode": ALL}, "className"),
        Output("new-summary", "children"),
        Output("new-next", "children"),
        Output("new-next", "disabled"),
        Output("new-back", "disabled"),
        Output("new-labeled-note", "className"),
        Input("new-state", "data"),
        State("new-data", "data"),
        prevent_initial_call=True,
    )
    def new_render(state, data):
        outs = ctx.outputs_list
        ids = {
            "protocols": [o["id"] for o in outs[3]],
            "sources": [o["id"] for o in outs[4]],
            "usecases": [o["id"] for o in outs[8]],
            "modes": [o["id"] for o in outs[10]],
        }
        v = view(state, data or {}, ids)
        return (
            *v["panels"],
            v["protocols"],
            v["sources"],
            v["sources_off"],
            v["existing"],
            v["generate"],
            v["usecases"],
            v["usecases_off"],
            v["modes"],
            v["summary"],
            v["next"],
            v["next_off"],
            v["back_off"],
            v["labeled_note"],
        )
