"""The New check wizard: a guided path through one check, from a capture to the comparison.

The `/new` page hosts the first three steps: **Capture**, **Use case**, and **Mode**. The later steps open the
existing pages in guided mode: **Run** opens Manual review, AI analysis, or both in turn; **Review** stays on the
agent run; and **Compare** opens Compare. A banner in the shell shows the wizard's progress on those pages, with
**Back** and **Next step**.

The wizard state lives in the shell's session store `wizard`, so it survives page changes. It holds
`{capture_id, requirement_id, mode, run_id, review_id, step}`, plus `part` (`manual` or `ai`, which half of
**Run** you're on), `source` (where the capture comes from), and `hello_for` (the use case whose hello world
the wizard created).
"""

from urllib.parse import urlencode

from dash import ALL, Input, Output, State, ctx, dcc, html, no_update

from janett_ai.ui.client import ApiClient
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
from janett_ui import Stepper

STEPS = [
    {"id": "capture", "label": "Capture"},
    {"id": "usecase", "label": "Use case"},
    {"id": "mode", "label": "Mode"},
    {"id": "run", "label": "Run"},
    {"id": "review", "label": "Review"},
    {"id": "compare", "label": "Compare"},
]
_STEP_IDS = [s["id"] for s in STEPS]
_ON_NEW = ("capture", "usecase", "mode")

MODES = {
    "manual": ("Manual", "You go through the packets and flag the ones that break the use case."),
    "ai": ("AI", "The agent investigates the capture and proposes rules. You approve the ones you trust."),
    "both": ("Both", "You review by hand first, then the agent runs. Compare shows how you did side by side."),
}
SOURCES = {
    "hello": ("Hello world", "A small capture with one planted fault for the use case you pick next. Recommended."),
    "existing": ("Existing capture", "A capture you uploaded or generated earlier."),
    "generate": ("Generate a capture", "A new demo capture with the faults you choose."),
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

NO_HELLO_WORLD = "No hello world yet"
NO_SKILL = "No approved skill yet, so the agent can't run on it."
GENERATE_FIRST = "Choose at least one fault, and then select Generate capture."


# Pure helpers: the wizard's state machine


def new_state(
    capture_id: int | None = None, requirement_id: str | None = None, mode: str | None = None, step: str | None = None
) -> dict:
    """Builds a fresh wizard state. Without `step`, it starts at the first step that still needs a choice."""
    if step not in _ON_NEW:
        step = "mode" if capture_id and requirement_id else "usecase" if capture_id else "capture"
    return {
        "capture_id": capture_id,
        "requirement_id": requirement_id,
        "mode": mode if mode in MODES else None,
        "run_id": None,
        "review_id": None,
        "step": step,
        "part": None,
        "source": "existing" if capture_id else "hello",
        "hello_for": None,
    }


def stops(mode: str | None) -> list[tuple[str, str | None]]:
    """Lists the wizard's stops as `(step, part)`. With **Both**, **Run** has two stops: manual, then AI."""
    tail = {
        "manual": [("run", "manual"), ("compare", None)],
        "ai": [("run", "ai"), ("review", None), ("compare", None)],
        "both": [("run", "manual"), ("run", "ai"), ("review", None), ("compare", None)],
    }.get(mode or "", [])
    return [(step, None) for step in _ON_NEW] + tail


def _position(state: dict) -> int:
    path = stops(state.get("mode"))
    here = (state.get("step"), state.get("part"))
    if here in path:
        return path.index(here)
    return next((i for i, (step, _) in enumerate(path) if step == state.get("step")), 0)


def _at(state: dict, index: int) -> dict:
    step, part = stops(state.get("mode"))[index]
    return {**state, "step": step, "part": part}


def next_step(state: dict) -> dict:
    """Returns the state at the next stop, or the same state at the last stop or before a mode is chosen."""
    index = _position(state)
    return _at(state, index + 1) if index + 1 < len(stops(state.get("mode"))) else dict(state)


def prev_step(state: dict) -> dict:
    """Returns the state at the previous stop, or the same state at the first stop."""
    index = _position(state)
    return _at(state, index - 1) if index > 0 else dict(state)


def go_to(state: dict, step: str) -> dict:
    """Returns the state at the first stop of `step`, or the same state when the mode has no such step."""
    path = stops(state.get("mode"))
    index = next((i for i, (s, _) in enumerate(path) if s == step), None)
    return dict(state) if index is None else _at(state, index)


def can_advance(state: dict, step: str) -> bool:
    """Says whether `step` has what it needs to move on. **Run** checks the half that `state["part"]` names."""
    if step == "capture":
        return state.get("source") == "hello" or state.get("capture_id") is not None
    if step == "usecase":
        return bool(state.get("requirement_id"))
    if step == "mode":
        return state.get("mode") in MODES and bool(state.get("capture_id")) and bool(state.get("requirement_id"))
    if step == "run":
        return state.get("review_id" if state.get("part") == "manual" else "run_id") is not None
    if step == "review":
        return state.get("run_id") is not None
    return step == "compare"


def stepper_steps(mode: str | None) -> list[dict]:
    """Returns the steps the stepper shows. Manual mode has no agent rules, so it has no **Review**."""
    return [s for s in STEPS if not (mode == "manual" and s["id"] == "review")]


def done_steps(state: dict) -> list[str]:
    """Lists the steps before the current one, which the stepper marks done."""
    here = state.get("step")
    done = []
    for step, _ in stops(state.get("mode"))[: _position(state)]:
        if step != here and step not in done:
            done.append(step)
    return done


def _query(state: dict, **extra) -> str:
    pairs = {"capture": state.get("capture_id"), "usecase": state.get("requirement_id"), **extra}
    return urlencode({k: v for k, v in pairs.items() if v is not None})


def url_for(state: dict) -> str:
    """Returns the page URL of the state's stop."""
    step, part = state.get("step"), state.get("part")
    if step in _ON_NEW:
        return "/new?" + _query(state, mode=state.get("mode"), step=step)
    if step == "run" and part == "manual":
        return "/manual?" + _query(state)
    if step in ("run", "review"):
        return f"/runs/{state['run_id']}" if state.get("run_id") else "/ai?" + _query(state)
    return "/compare?" + _query(state)


def banner_page(state: dict | None) -> str | None:
    """Names the page whose guided banner the state shows: `manual`, `ai`, `compare`, or None."""
    if not state:
        return None
    step = state.get("step")
    if step == "run":
        return "manual" if state.get("part") == "manual" else "ai"
    return {"review": "ai", "compare": "compare"}.get(step)


def banner_text(state: dict) -> str:
    """Tells you what to do on the current stop."""
    req, step, part = state.get("requirement_id"), state.get("step"), state.get("part")
    if step == "run" and part == "manual":
        then = "the AI analysis" if state.get("mode") == "both" else "Compare"
        if state.get("review_id") is not None:
            return f"Review submitted. Select Next step to go on to {then}."
        return f"Select Start review, flag the packets that break {req}, and then select Submit review."
    if step == "run":
        if state.get("run_id") is not None:
            return "The agent is on it. Follow its steps below, then select Next step to review its rules."
        return f"Select Run agent. The agent investigates the capture for {req}, and each step appears below."
    if step == "review":
        return "Under Proposed rules, approve the rules you trust. Code runs only the rules you approve."
    return (
        "Here you, the agent, and the approved rules sit side by side."
        " Select Run approved rules to score the rules too, and then select Finish."
    )


def next_label(state: dict) -> str:
    return "Finish" if state.get("step") == "compare" else "Next step"


def record_review(wizard: dict | None, capture_id: int, review_id: int):
    """Returns the wizard state with your submitted review, or `no_update` outside the wizard's manual run."""
    if not wizard or wizard.get("step") != "run" or wizard.get("part") != "manual":
        return no_update
    return {**wizard, "review_id": review_id, "capture_id": capture_id}


def record_run(wizard: dict | None, capture_id: int, requirement_id: str, run_id: int):
    """Returns the wizard state with the started agent run, or `no_update` outside the wizard's AI run.

    The wizard follows the run you started, so a changed capture or use case carries on to **Compare**.
    """
    if not wizard or wizard.get("step") != "run" or wizard.get("part") != "ai":
        return no_update
    return {**wizard, "run_id": run_id, "capture_id": capture_id, "requirement_id": requirement_id}


def choose(state: dict, kind: str, value) -> dict:
    """Returns the state after a choice on `/new`: a capture `source`, a `capture`, a `usecase`, or a `mode`."""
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
    """Returns the newest approved skill version that covers a use case, or None."""
    approved = [
        s
        for s in skills
        if s.get("status") == "approved" and requirement_id in (s.get("skill") or {}).get("covers", [])
    ]
    return max(approved, key=lambda s: s["version"], default=None)


# The /new page's actions


def _with_capture(client: ApiClient, data: dict, capture_id: int) -> dict:
    """Reloads the captures after one is made, since the create calls return no name.

    If the reload fails, the new capture is listed under its ID, so the summary still shows it.
    """
    captures, alert = _guarded(client.captures)
    if alert is not None or not any(c["id"] == capture_id for c in captures):
        captures = [{"id": capture_id, "name": f"Capture {capture_id}"}, *data.get("captures", [])]
    return {**data, "captures": captures}


def update(
    client: ApiClient, state: dict, data: dict, trigger, value, faults: list[str] | None, picked: int | None = None
):
    """Applies one action on `/new`. Returns `(state, data, alert, wizard, href)`; unchanged parts are `no_update`.

    `trigger` is the triggering component's ID and `value` its new value; `picked` is the capture dropdown's value. **Next** on **Use case** creates the
    hello world when that's the source. **Next** on **Mode** starts the guided run: it saves the state to the
    shell's `wizard` store and opens the run's page.
    """
    unchanged = (no_update,) * 5
    kind = trigger.get("type") if isinstance(trigger, dict) else trigger
    if kind == "new-stepper":
        if value == state["step"] or value not in done_steps(state):
            return unchanged
        return go_to(state, value), no_update, no_update, no_update, no_update
    if kind == "new-back":
        return prev_step(state), no_update, no_update, no_update, no_update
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
        data = _with_capture(client, data, capture["id"])
        state = {**state, "capture_id": capture["id"], "hello_for": state["requirement_id"]}
        return next_step(state), data, None, no_update, no_update
    following = next_step(state)
    if following["step"] in _ON_NEW:
        return following, no_update, no_update, no_update, no_update
    started = {**following, "run_id": None, "review_id": None}
    return no_update, no_update, None, started, url_for(started)


# Views

_CHOICE = (
    "flex h-full w-full flex-col items-start gap-1 rounded-xl border bg-surface p-4 text-left shadow-sm"
    " shadow-black/5 transition-colors focus-visible:outline-2 focus-visible:outline-offset-2"
    " focus-visible:outline-violet-500 disabled:cursor-not-allowed disabled:opacity-50"
)
CHOICE_IDLE = _CHOICE + " border-line hover:border-violet-500/50 enabled:hover:bg-raised"
CHOICE_ON = _CHOICE + " border-violet-500 bg-violet-500/5 ring-2 ring-violet-500/30"
_HIDDEN = "hidden"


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
        className=_HIDDEN,
    )


def _capture_panel(captures: list[dict]) -> html.Section:
    faults = dcc.Checklist(
        id="new-faults",
        options=[{"label": " " + label, "value": key} for key, label in FAULTS.items()],
        value=[],
        className="jn-switch grid gap-2 text-sm text-fg sm:grid-cols-2",
    )
    return _panel(
        "new-panel-capture",
        "Choose a capture",
        "A capture is a recording of DIS network traffic. Start from a hello world if you're new.",
        [
            html.Div(
                [_choice_button({"type": "new-source", "source": key}, *SOURCES[key]) for key in SOURCES],
                className="grid gap-3 md:grid-cols-3",
            ),
            html.Div(
                [
                    html.Label("Capture", className=LABEL, htmlFor="new-capture"),
                    dcc.Dropdown(
                        id="new-capture",
                        options=capture_options(captures),
                        placeholder="Select a capture",
                        className="jn-dropdown",
                    ),
                ],
                id="new-existing",
                className=_HIDDEN,
            ),
            html.Div(
                [
                    html.P("Faults to plant", className=LABEL),
                    faults,
                    html.Button("Generate capture", id="new-generate", n_clicks=0, className=BUTTON_PRIMARY + " mt-4"),
                ],
                id="new-generate-box",
                className=_HIDDEN,
            ),
        ],
    )


def capture_options(captures: list[dict]) -> list[dict]:
    return [{"label": f"{c['id']}: {c['name']}", "value": c["id"]} for c in captures]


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
                ],
                id={"type": "new-usecase", "req": r["id"]},
                n_clicks=0,
                className=CHOICE_IDLE,
            )
        )
    body = (
        html.Div(cards, className="grid gap-3 md:grid-cols-2 xl:grid-cols-3")
        if cards
        else empty_note("No use cases to check yet.")
    )
    return _panel(
        "new-panel-usecase",
        "Choose a use case",
        "A use case is one requirement from the DIS standard. Each card names the skill that briefs the agent on it.",
        [body],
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
    """Shows the choices so far: capture, use case, and mode."""
    captures = data.get("captures", [])
    found = next((c for c in captures if c["id"] == state.get("capture_id")), None)
    if found:
        capture_text = f"{found['id']}: {found['name']}"
    elif state.get("capture_id"):
        capture_text = f"No capture {state['capture_id']}"
    elif state.get("source") == "hello":
        capture_text = "A hello world for the use case"
    else:
        capture_text = "Not chosen"
    req = next((r for r in data.get("requirements", []) if r["id"] == state.get("requirement_id")), None)
    if req:
        usecase_text = f"{req['id']}  {req['title']}"
    elif state.get("requirement_id"):
        usecase_text = f"No use case {state['requirement_id']}"
    else:
        usecase_text = "Not chosen"
    mode = MODES.get(state.get("mode") or "")
    return html.Dl(
        [
            _fact("Capture", capture_text),
            _fact("Use case", usecase_text),
            _fact("Mode", mode[0] if mode else "Not chosen"),
        ],
        className="grid gap-4 sm:grid-cols-3",
    )


def layout(
    client: ApiClient,
    capture: str | None = None,
    usecase: str | None = None,
    mode: str | None = None,
    step: str | None = None,
    **_query,
) -> html.Div:
    """Builds `/new`. It reads `capture`, `usecase`, `mode`, and `step` from the query string."""
    captures, capture_alert = _guarded(client.captures)
    requirements, requirement_alert = _guarded(client.requirements)
    skills, skill_alert = _guarded(client.skills)
    alerts = [a for a in (capture_alert, requirement_alert, skill_alert) if a is not None]
    reviewable = [r for r in requirements or [] if r.get("drafting") == "now"]
    capture_id = query_int(capture)
    state = new_state(capture_id, usecase or None, mode, step)
    data = {"captures": captures or [], "requirements": reviewable}
    page = html.Div(
        [
            dcc.Location(id="new-url", refresh="callback-nav"),
            *alerts,
            html.Div(
                [
                    html.H1("New check", className="text-2xl font-semibold tracking-tight text-fg"),
                    html.P(
                        "Pick a capture, a use case, and how to check it. The wizard then walks you through the"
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
                [_capture_panel(data["captures"]), _usecase_panel(reviewable, skills or []), _mode_panel()],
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
    return {
        key: [i for i in ids if i.get("type") == kind]
        for key, kind in (("sources", "new-source"), ("usecases", "new-usecase"), ("modes", "new-mode"))
    }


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
    lists = {"new-source": ("sources", None), "new-usecase": ("usecases", "usecases_off"), "new-mode": ("modes", None)}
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
    hello_ok = {r["id"]: bool(r.get("hello_world")) for r in data.get("requirements", [])}
    on_mode = step == "mode"
    return {
        "steps": stepper_steps(state.get("mode")),
        "active": step,
        "done": done_steps(state),
        "panels": [_HIDDEN if step != s else "" for s in _ON_NEW],
        "sources": [CHOICE_ON if i["source"] == state.get("source") else CHOICE_IDLE for i in outputs["sources"]],
        "existing": "mt-5" if state.get("source") == "existing" else _HIDDEN,
        "generate": "mt-5" if state.get("source") == "generate" else _HIDDEN,
        "usecases": [
            CHOICE_ON if i["req"] == state.get("requirement_id") else CHOICE_IDLE for i in outputs["usecases"]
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


# The shell's guided banner


def banner() -> html.Div:
    """Builds the guided banner that the shell shows above Manual review, AI analysis, and Compare."""
    return html.Div(
        [
            dcc.Location(id="wizard-url", refresh="callback-nav"),
            html.Div(
                [
                    html.Div(
                        [
                            html.Span(
                                "Guided check",
                                className="rounded-full bg-violet-500/15 px-2 py-0.5 text-xs font-semibold"
                                " text-violet-700 dark:text-violet-300",
                            ),
                            html.P(id="wizard-text", className="text-sm text-fg"),
                        ],
                        className="flex flex-wrap items-center gap-3",
                    ),
                    html.Div(
                        [
                            html.Button(
                                "Leave guided mode",
                                id="wizard-exit",
                                n_clicks=0,
                                className=BUTTON + " border-transparent shadow-none",
                            ),
                            html.Button(
                                [icon("arrow", "size-3.5 rotate-180"), "Back"],
                                id="wizard-back",
                                n_clicks=0,
                                className=BUTTON,
                            ),
                            html.Button("Next step", id="wizard-next", n_clicks=0, className=BUTTON_PRIMARY),
                        ],
                        className="flex flex-wrap items-center gap-2",
                    ),
                ],
                className="flex flex-wrap items-center justify-between gap-3",
            ),
            Stepper(id="wizard-stepper", steps=STEPS, active=None, done=[], className="mt-4"),
        ],
        id="wizard-banner",
        className=_HIDDEN,
    )


BANNER_ON = "mb-6 rounded-xl border border-violet-500/40 bg-violet-500/5 px-5 py-4 shadow-sm"


def banner_props(pathname: str | None, state: dict | None) -> tuple:
    """Returns `(className, steps, active, done, text, next label, next disabled)` for the guided banner."""
    from janett_ai.ui.shell import page_of

    page = banner_page(state)
    if page is None or page_of(pathname) != page:
        return _HIDDEN, no_update, no_update, no_update, no_update, no_update, no_update
    return (
        BANNER_ON,
        stepper_steps(state.get("mode")),
        state["step"],
        done_steps(state),
        banner_text(state),
        next_label(state),
        not can_advance(state, state["step"]),
    )


def banner_action(state: dict | None, trigger: str, value, here: str):
    """Moves the wizard from the banner. Returns `(wizard, href)`; `here` is the current path and query."""
    if not state:
        return no_update, no_update
    if trigger == "wizard-exit" or (trigger == "wizard-next" and state.get("step") == "compare"):
        return None, no_update
    if trigger == "wizard-next":
        if not can_advance(state, state["step"]):
            return no_update, no_update
        moved = next_step(state)
    elif trigger == "wizard-back":
        moved = prev_step(state)
    elif trigger == "wizard-stepper":
        if value == state["step"] or value not in done_steps(state):
            return no_update, no_update
        moved = go_to(state, value)
    else:
        return no_update, no_update
    href = url_for(moved)
    # The run's page keeps the query string it opened with, so a bare path that matches it is the same page.
    return moved, (no_update if href in (here, here.split("?", 1)[0]) else href)


# Wiring


def stepper_props(state: dict) -> tuple[list[dict], str, list[str]]:
    """Returns the stepper's `(steps, active, done)` for a state."""
    return stepper_steps(state.get("mode")), state["step"], done_steps(state)


def register(app, client: ApiClient) -> None:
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
        trigger = ctx.triggered_id
        value = ctx.triggered[0]["value"] if ctx.triggered else None
        is_button = trigger not in ("new-stepper", "new-capture")
        if trigger is None or (is_button and not value):
            return (no_update,) * 9
        new, new_data, alert, wizard, href = update(client, state, data, trigger, value, faults, picked)
        options = capture_options(new_data["captures"]) if new_data is not no_update else no_update
        shown = state if new is no_update else new
        return new, new_data, alert, wizard, href, options, *stepper_props(shown)

    @app.callback(
        Output("new-panel-capture", "className"),
        Output("new-panel-usecase", "className"),
        Output("new-panel-mode", "className"),
        Output({"type": "new-source", "source": ALL}, "className"),
        Output("new-existing", "className"),
        Output("new-generate-box", "className"),
        Output({"type": "new-usecase", "req": ALL}, "className"),
        Output({"type": "new-usecase", "req": ALL}, "disabled"),
        Output({"type": "new-mode", "mode": ALL}, "className"),
        Output("new-summary", "children"),
        Output("new-next", "children"),
        Output("new-next", "disabled"),
        Output("new-back", "disabled"),
        Input("new-state", "data"),
        State("new-data", "data"),
        prevent_initial_call=True,
    )
    def new_render(state, data):
        outs = ctx.outputs_list
        ids = {
            "sources": [o["id"] for o in outs[3]],
            "usecases": [o["id"] for o in outs[6]],
            "modes": [o["id"] for o in outs[8]],
        }
        v = view(state, data or {}, ids)
        return (
            *v["panels"],
            v["sources"],
            v["existing"],
            v["generate"],
            v["usecases"],
            v["usecases_off"],
            v["modes"],
            v["summary"],
            v["next"],
            v["next_off"],
            v["back_off"],
        )


def banner_update(trigger, active, state: dict | None, pathname: str | None, search: str | None) -> tuple:
    """Handles every banner event. Returns `(wizard, href, *banner props)`.

    A move recomputes the banner for the page it opens, so the banner doesn't blink off on the way.
    """
    wizard, href = no_update, no_update
    if trigger in ("wizard-next", "wizard-back", "wizard-exit", "wizard-stepper"):
        wizard, href = banner_action(state, trigger, active, (pathname or "") + (search or ""))
    shown = state if wizard is no_update else wizard
    path = href.split("?", 1)[0] if isinstance(href, str) else pathname
    return wizard, href, *banner_props(path, shown)


def register_banner(app) -> None:
    """Wires the shell's guided banner. Its one callback reads shell components only.

    It both reads the stepper's clicks and sets the stepper, so it is one callback: two would form a cycle.
    """

    @app.callback(
        Output("wizard", "data"),
        Output("wizard-url", "href"),
        Output("wizard-banner", "className"),
        Output("wizard-stepper", "steps"),
        Output("wizard-stepper", "active"),
        Output("wizard-stepper", "done"),
        Output("wizard-text", "children"),
        Output("wizard-next", "children"),
        Output("wizard-next", "disabled"),
        Input("url", "pathname"),
        Input("wizard", "data"),
        Input("wizard-next", "n_clicks"),
        Input("wizard-back", "n_clicks"),
        Input("wizard-exit", "n_clicks"),
        Input("wizard-stepper", "active"),
        State("url", "search"),
    )
    def guide(pathname, state, _next, _back, _exit, active, search):
        trigger = ctx.triggered_id
        clicked = ctx.triggered and ctx.triggered[0]["value"]
        if trigger in ("wizard-next", "wizard-back", "wizard-exit") and not clicked:
            trigger = None
        return banner_update(trigger, active, state, pathname, search)
