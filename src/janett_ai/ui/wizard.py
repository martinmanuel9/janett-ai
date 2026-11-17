"""The New check wizard's state machine and the guided banner that the shell shows on the later steps.

The wizard state lives in the shell's session store `wizard`, so it survives page changes. It holds
`{protocol, capture_id, requirement_id, mode, run_id, review_id, step}`, plus `part` (`manual` or `ai`, which half of
**Run** you're on), `source` (where the capture comes from), `hello_for` (the requirement whose hello world
the wizard created), and `run_status` and `run_error` (how the agent run went, which the AI page records).
Every helper here is pure, except the banner's layout and wiring.
"""

from urllib.parse import urlencode

from dash import Input, Output, State, ctx, dcc, html, no_update

from janett_ai.ui.common import BUTTON, BUTTON_PRIMARY, icon, page_of
from janett_ui import Stepper

# The class that hides a panel or the banner.
HIDDEN = "hidden"

STEPS = [
    {"id": "capture", "label": "Capture"},
    {"id": "usecase", "label": "Requirement (use case)"},
    {"id": "mode", "label": "Mode"},
    {"id": "run", "label": "Run"},
    {"id": "review", "label": "Review"},
    {"id": "compare", "label": "Compare"},
]
ON_NEW = ("capture", "usecase", "mode")

MODES = {
    "manual": ("Manual", "You go through the packets and flag the ones that break the requirement."),
    "ai": ("AI", "The agent investigates the capture and proposes rules. You approve the ones you trust."),
    "both": ("Both", "You review by hand first, then the agent runs. Compare shows how you did side by side."),
}

# Pure helpers: the wizard's state machine


def new_state(
    capture_id: int | None = None,
    requirement_id: str | None = None,
    mode: str | None = None,
    step: str | None = None,
    source: str | None = None,
    protocol: str | None = None,
) -> dict:
    """Builds a fresh wizard state. Without `step`, it starts at the first step that still needs a choice.

    With `source="hello"` and a capture, the capture is the hello world of `requirement_id`, as Home's **Try it**
    makes it, so choosing another requirement later drops it. `protocol` is "dis", the default, or "ipv6".
    """
    if step not in ON_NEW:
        step = "mode" if capture_id and requirement_id else "usecase" if capture_id else "capture"
    hello = source == "hello" and bool(capture_id) and bool(requirement_id)
    return {
        "protocol": "ipv6" if protocol == "ipv6" else "dis",
        "capture_id": capture_id,
        "requirement_id": requirement_id,
        "mode": mode if mode in MODES else None,
        "run_id": None,
        "run_status": None,
        "run_error": None,
        "review_id": None,
        "step": step,
        "part": None,
        "source": "existing" if capture_id and not hello else "hello",
        "hello_for": requirement_id if hello else None,
    }


def stops(mode: str | None) -> list[tuple[str, str | None]]:
    """Lists the wizard's stops as `(step, part)`. With **Both**, **Run** has two stops: manual, then AI."""
    tail = {
        "manual": [("run", "manual"), ("compare", None)],
        "ai": [("run", "ai"), ("review", None), ("compare", None)],
        "both": [("run", "manual"), ("run", "ai"), ("review", None), ("compare", None)],
    }.get(mode or "", [])
    return [(step, None) for step in ON_NEW] + tail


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
    if step == "run" and state.get("part") == "manual":
        return state.get("review_id") is not None
    if step in ("run", "review"):
        return state.get("run_id") is not None and state.get("run_status") == "done"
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
    if step in ON_NEW:
        hello = "hello" if state.get("hello_for") else None
        return "/new?" + _query(state, mode=state.get("mode"), step=step, source=hello)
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


# The longest error the banner quotes; the page shows the whole error.
_REASON_CHARS = 120


def short_reason(error: str | None) -> str:
    """Returns the first line of a run's error, cut to a length that fits the banner."""
    lines = (error or "").strip().splitlines()
    line = lines[0].strip().rstrip(".") if lines else "no details"
    return line if len(line) <= _REASON_CHARS else line[: _REASON_CHARS - 1].rstrip() + "…"


def _run_text(state: dict) -> str:
    status = state.get("run_status")
    if status == "failed":
        return f"The run failed: {short_reason(state.get('run_error'))}. Check the model, then select Run agent again."
    if status == "stopped":
        return "The run stopped before it finished. Select Run agent to start a new one."
    if status == "done":
        return "The agent finished. Read its steps below, then select Next step to review its rules."
    return "The agent is on it. Follow its steps below. Next step turns on when the run finishes."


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
            return _run_text(state)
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
    """Returns the wizard state with your submitted review, or `no_update` when it doesn't belong to the wizard.

    It belongs when the wizard is on its manual run and the review is of the wizard's capture: a review of
    another capture would pair the wizard's requirement with packets it never checked.
    """
    if not wizard or wizard.get("step") != "run" or wizard.get("part") != "manual":
        return no_update
    if capture_id != wizard.get("capture_id"):
        return no_update
    return {**wizard, "review_id": review_id}


def review_mismatch(wizard: dict | None, capture_id: int) -> str | None:
    """Says why the wizard didn't take a review of another capture, or returns None when there's nothing to say."""
    if not wizard or wizard.get("step") != "run" or wizard.get("part") != "manual":
        return None
    if capture_id == wizard.get("capture_id"):
        return None
    return (
        f"The guided check didn't move on: you reviewed capture {capture_id}, and the check is on capture"
        f" {wizard.get('capture_id')}. Review capture {wizard.get('capture_id')} to go on."
    )


def record_run(
    wizard: dict | None,
    capture_id: int,
    requirement_id: str,
    run_id: int,
    status: str = "running",
    error: str | None = None,
):
    """Returns the wizard state with the started or replayed agent run, or `no_update` outside the wizard's AI run.

    The wizard follows the run you started, so a changed capture or requirement carries on to **Compare**. Your
    manual review was of the old pair, so a change drops it rather than compare it against the wrong capture.
    `status` and `error` are the run's: a new run is running, and a replayed run, or one that fails at once, may
    already be done or failed.
    """
    if not wizard or wizard.get("step") != "run" or wizard.get("part") != "ai":
        return no_update
    changed = (capture_id, requirement_id) != (wizard.get("capture_id"), wizard.get("requirement_id"))
    review_id = None if changed else wizard.get("review_id")
    return {
        **wizard,
        "run_id": run_id,
        "run_status": status,
        "run_error": error,
        "capture_id": capture_id,
        "requirement_id": requirement_id,
        "review_id": review_id,
    }


def record_run_status(wizard: dict | None, run: dict):
    """Returns the wizard state with the status of its agent run, or `no_update` when nothing changes.

    Only the wizard's own run counts, and only while the wizard is on **Run** or **Review**, so a run you open
    outside guided mode never touches it.
    """
    if not wizard or wizard.get("step") not in ("run", "review") or wizard.get("run_id") != run.get("id"):
        return no_update
    status, error = run.get("status"), run.get("error")
    if (status, error) == (wizard.get("run_status"), wizard.get("run_error")):
        return no_update
    return {**wizard, "run_status": status, "run_error": error}


def stepper_props(state: dict) -> tuple[list[dict], str, list[str]]:
    """Returns the stepper's `(steps, active, done)` for a state."""
    return stepper_steps(state.get("mode")), state["step"], done_steps(state)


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
        className=HIDDEN,
    )


BANNER_ON = "mb-6 rounded-xl border border-violet-500/40 bg-violet-500/5 px-5 py-4 shadow-sm"


def banner_props(pathname: str | None, state: dict | None) -> tuple:
    """Returns `(className, steps, active, done, text, next label, next disabled)` for the guided banner."""
    page = banner_page(state)
    if page is None or page_of(pathname) != page:
        return HIDDEN, no_update, no_update, no_update, no_update, no_update, no_update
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
