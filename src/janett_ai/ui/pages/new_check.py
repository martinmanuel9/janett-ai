"""The New check wizard: a guided path through one check, from a capture to the comparison.

The `/new` page hosts the first three steps: **Capture**, **Use case**, and **Mode**. The later steps open the
existing pages in guided mode: **Run** opens Manual review, AI analysis, or both in turn; **Review** stays on the
agent run; and **Compare** opens Compare. A banner in the shell shows the wizard's progress on those pages, with
**Back** and **Next step**.

The state machine and the banner live in `janett_ai.ui.wizard`.
"""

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


# Pure helpers for /new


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

    `trigger` is the triggering component's ID and `value` its new value; `picked` is the capture dropdown's
    value. **Next** on **Use case** creates the hello world when that's the source. **Next** on **Mode** starts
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
    options = capture_options(new_data["captures"]) if new_data is not no_update else no_update
    shown = state if new is no_update else new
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
    source: str | None = None,
    **_query,
) -> html.Div:
    """Builds `/new`. It reads `capture`, `usecase`, `mode`, `step`, and `source` from the query string.

    `source=hello` says that the capture is the use case's hello world, as Home's **Try it** makes it.
    """
    captures, capture_alert = _guarded(client.captures)
    requirements, requirement_alert = _guarded(client.requirements)
    skills, skill_alert = _guarded(client.skills)
    alerts = [a for a in (capture_alert, requirement_alert, skill_alert) if a is not None]
    reviewable = [r for r in requirements or [] if r.get("drafting") == "now"]
    capture_id = query_int(capture)
    state = new_state(capture_id, usecase or None, mode, step, source)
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
        "panels": [HIDDEN if step != s else "" for s in ON_NEW],
        "sources": [CHOICE_ON if i["source"] == state.get("source") else CHOICE_IDLE for i in outputs["sources"]],
        "existing": "mt-5" if state.get("source") == "existing" else HIDDEN,
        "generate": "mt-5" if state.get("source") == "generate" else HIDDEN,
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


# Wiring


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
        value = ctx.triggered[0]["value"] if ctx.triggered else None
        return respond(client, ctx.triggered_id, value, state, data, faults, picked)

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
