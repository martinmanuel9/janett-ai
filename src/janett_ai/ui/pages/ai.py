"""The AI Enabler page: run the agent on one requirement and follow every step in plain language.

The requirements follow the chosen capture's protocol, and the API briefs the agent with that protocol's skill.

The layout builds every component once, with a stable ID. While a run is running, the poll callback updates only
their props, so the timeline never remounts and an open **Show raw** expander stays open.
"""

from dash import ALL, Input, Output, State, ctx, dcc, html, no_update

from janett_ai.ui import agent
from janett_ai.ui.citations import citation_panel, register_citations
from janett_ai.ui.client import ApiClient, ApiError
from janett_ai.ui.common import (
    BUTTON,
    LABEL,
    _clicked,
    _guarded,
    capture_protocols,
    error_alert,
    icon,
    query_int,
    use_case_options,
)
from janett_ai.ui.inspector import inspector_panel, register_inspector
from janett_ai.ui.pages.ai_views import component_card, history_options, missing_run, run_state, run_view
from janett_ai.ui.wizard import record_run, record_run_status
from janett_ui import BorderBeam, ShimmerButton

_DROPDOWN = "jn-dropdown"
# `jn-number` draws the value large and centered between the − and + buttons (styles.css).
_NUMBER = "jn-number w-full rounded-lg border border-line bg-surface text-fg focus-within:outline-2 focus-within:outline-violet-500"


THINK_HINT = "Slower; can stall small models."


def run_url(run_id: int) -> str:
    """Returns the page URL of an agent run."""
    return f"/runs/{run_id}"


def _labeled(label: str, control, hint: str | None = None) -> html.Div:
    children = [html.Label(label, className=LABEL), control]
    if hint:
        children.append(html.P(hint, className="mt-1 text-xs text-muted"))
    return html.Div(children, className="min-w-0")


def _controls(
    options: dict, run: dict | None, history: list[dict], running: bool, preselect: dict | None = None
) -> BorderBeam:
    """Builds the controls. Without a run, `preselect` (`{capture_id, requirement_id}`) chooses the dropdowns.

    On `/ai` the capture and requirement pickers remember your choice for the session. A run's page turns that
    off, so the pickers show the run's own capture and requirement, never a choice remembered from another one.
    """
    picked = {"capture_id": run["capture_id"], "requirement_id": run["requirement_id"]} if run else preselect or {}
    remember = run is None
    # The requirements are the chosen capture's protocol's. A capture that the session remembers narrows them once
    # the page mounts.
    use_cases = use_case_options(options["requirement_rows"], options["protocols"], picked.get("capture_id"))
    # Thinking starts off for every run, even after a run that used it, since it can stall a small model (D84).
    think = html.Div(
        [
            dcc.Checklist(
                id="agent-think",
                options=[{"label": " Show thinking", "value": "think"}],
                value=[],
                className="jn-switch text-sm text-fg",
            ),
            html.Span(THINK_HINT, id="agent-think-hint", className="text-xs text-muted"),
        ],
        className="flex flex-col",
    )
    actions = html.Div(
        [
            think,
            html.Div(
                [
                    html.Button(
                        [icon("stop", "size-3.5"), "Stop"],
                        id="agent-stop",
                        n_clicks=0,
                        disabled=not running,
                        className=BUTTON,
                    ),
                    ShimmerButton("Run agent", id="agent-run", n_clicks=0, disabled=running),
                ],
                className="flex items-center gap-3",
            ),
        ],
        className="mt-5 flex flex-wrap items-center justify-between gap-4 border-t border-line pt-4",
    )
    return BorderBeam(
        [
            html.Div(
                [
                    _labeled(
                        "Capture",
                        dcc.Dropdown(
                            id="agent-capture",
                            options=options["captures"],
                            value=picked.get("capture_id"),
                            placeholder="Select a capture",
                            className=_DROPDOWN,
                            persistence=remember,
                            persistence_type="session",
                        ),
                    ),
                    _labeled(
                        "Requirement (use case)",
                        dcc.Dropdown(
                            id="agent-requirement",
                            options=use_cases,
                            value=picked.get("requirement_id"),
                            placeholder="Select a requirement",
                            className=_DROPDOWN,
                            persistence=remember,
                            persistence_type="session",
                        ),
                    ),
                    _labeled(
                        "Model",
                        dcc.Dropdown(
                            id="agent-model",
                            options=options["models"],
                            value=(run or {}).get("model") or options["default_model"],
                            clearable=False,
                            className=_DROPDOWN,
                        ),
                    ),
                    _labeled(
                        "Earlier runs",
                        dcc.Dropdown(
                            id="agent-history",
                            options=history,
                            value=None,
                            placeholder="Replay an earlier run",
                            className=_DROPDOWN,
                        ),
                    ),
                ],
                className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4",
            ),
            html.Div(
                [
                    _labeled(
                        "Observer packets",
                        dcc.Input(
                            id="agent-observer-budget",
                            type="number",
                            min=0,
                            max=agent.MAX_OBSERVER_BUDGET,
                            step=1,
                            value=(run or {}).get("observer_budget", agent.DEFAULT_OBSERVER_BUDGET),
                            className=_NUMBER,
                        ),
                        f"Packets the observer reviews, 0–{agent.MAX_OBSERVER_BUDGET}",
                    ),
                    _labeled(
                        "Policy check",
                        dcc.Dropdown(
                            id="agent-critic",
                            options=[
                                {"label": "Automatic", "value": "auto"},
                                {"label": "None", "value": "none"},
                                *options["models"],
                            ],
                            # A run records the critic it used; the form can't tell that it was automatic.
                            value=(run.get("critic_model") or "none") if run else "auto",
                            clearable=False,
                            className=_DROPDOWN,
                        ),
                    ),
                ],
                className="mt-4 grid gap-4 sm:grid-cols-2",
            ),
            actions,
        ],
        id="ai-beam",
        active=running,
        className="p-5 shadow-sm",
    )


def replay_run(client: ApiClient, wizard: dict | None, run_id: int | None):
    """Opens an earlier run. Returns `(href, wizard)`.

    In a guided check's AI run, the wizard follows the replayed run, as it follows one you start, so **Next step**
    works on it. Outside guided mode the wizard is left alone.
    """
    if not run_id:
        return no_update, no_update
    if not wizard or wizard.get("step") != "run" or wizard.get("part") != "ai":
        return run_url(run_id), no_update
    run, alert = _guarded(lambda: client.agent_run(run_id))
    if alert is not None:
        return run_url(run_id), no_update
    return run_url(run_id), record_run(wizard, run["capture_id"], run["requirement_id"], run_id, run["status"])


def run_outcome(run: dict | None) -> dict | None:
    """Returns how a run stands, `{id, status, error}`, for the guided banner, or None without a run."""
    return None if run is None else {"id": run["id"], "status": run["status"], "error": run.get("error")}


def _options(client: ApiClient) -> tuple[dict, list]:
    """Loads the dropdown choices; a failed call leaves its list empty and adds a message."""
    errors = []

    def load(fetch):
        result, alert = _guarded(fetch)
        if alert is not None:
            errors.append(alert)
        return result or []

    captures, requirements, models = load(client.captures), load(client.requirements), load(client.models)
    default = next((m["id"] for m in models if m.get("default")), models[0]["id"] if models else None)
    return {
        "captures": [{"label": f"{c['id']}: {c['name']}", "value": c["id"]} for c in captures],
        "requirement_rows": requirements,
        "protocols": capture_protocols(captures),
        "models": [{"label": m["label"], "value": m["id"]} for m in models],
        "default_model": default,
    }, errors


def _live_run(client: ApiClient) -> tuple[dict | None, list]:
    """Returns the run that is still running, if any, and the alerts of the calls that failed."""
    runs, alert = _guarded(client.agent_runs)
    live = next((r for r in runs or [] if r.get("status") == "running"), None)
    run = None
    if live is not None:
        run, alert = _guarded(lambda: client.agent_run(live["id"]))
    return run, [alert] if alert is not None else []


def layout(
    client: ApiClient, run_id: str | None = None, capture: str | None = None, usecase: str | None = None, **_query
) -> html.Div:
    """Builds the page. With `run_id`, the page opens that run; a missing run shows a friendly panel.

    With `capture` or `usecase` from the query string, as the New check wizard sends, the page preselects them.
    Otherwise, without `run_id`, it opens the run that is still running, if any, so the sidebar link leads back.
    """
    run, found = None, []
    preselect = {"capture_id": query_int(capture), "requirement_id": usecase}
    if run_id is None:
        if not (capture or usecase):
            run, found = _live_run(client)
    elif not str(run_id).isdigit():
        return missing_run(str(run_id))
    else:
        try:
            run = client.agent_run(int(run_id))
        except ApiError as exc:
            if exc.status == 404:
                return missing_run(str(run_id))
            return html.Div(error_alert(exc.message))
    options, errors = _options(client)
    if not any(o["value"] == preselect["capture_id"] for o in options["captures"]):
        preselect["capture_id"] = None
    allowed = use_case_options(options["requirement_rows"], options["protocols"], preselect["capture_id"])
    if not any(o["value"] == preselect["requirement_id"] for o in allowed):
        preselect["requirement_id"] = None
    errors = found + errors
    history = []
    if run is not None:
        runs, alert = _guarded(lambda: client.agent_runs(run["capture_id"]))
        history = history_options(runs or [])
        errors += [alert] if alert is not None else []
    state = run_state(run, options["requirement_rows"])
    header = html.Div(
        [
            html.Div(
                [
                    html.H1("AI Enabler", className="text-2xl font-semibold tracking-tight text-fg"),
                    html.P(
                        "Run the agent on one requirement and follow each step in plain language."
                        " The AI proposes, code decides, and you approve.",
                        className="mt-1 max-w-2xl text-sm text-muted",
                    ),
                ]
            ),
            html.Div(state["status"], id="agent-status", className="min-w-0"),
        ],
        className="flex flex-wrap items-end justify-between gap-4",
    )
    return html.Div(
        [
            # Start and replay move the browser to /runs/<id>, so going back to a run is a link, not lost state.
            dcc.Location(id="ai-url", refresh="callback-nav"),
            *errors,
            header,
            _controls(options, run, history, state["running"], preselect),
            run_view(state),
            dcc.Store(id="agent-run-id", data=run["id"] if run else None),
            # How the run stands. A guided check follows it, so its banner knows when the run fails or ends. It starts
            # empty: Dash doesn't call `follow_run` for a page's first render, so the first poll sets it.
            dcc.Store(id="agent-run-outcome"),
            dcc.Store(id="agent-tick", data=0),
            dcc.Store(id="agent-stopping"),  # ID of the run that Stop asked to stop
            dcc.Store(id="ai-selected", data=0),
            dcc.Store(id="ai-requirements", data=options["requirement_rows"]),
            dcc.Store(id="ai-capture-protocols", data=options["protocols"]),
            dcc.Interval(id="agent-poll", interval=1000, disabled=run is None),
            inspector_panel("ai"),
            citation_panel("ai-cite"),
        ],
        className="flex flex-col gap-6",
    )


# Wiring

_RUN_OUTPUTS = [
    ("ai-timeline", "steps", "steps"),
    ("ai-timeline-empty", "children", "timeline_empty"),
    ("ai-observer", "children", "observer"),
    ("ai-canvas", "active", "active"),
    ("ai-canvas", "previous", "previous"),
    ("ai-canvas", "done", "done"),
    ("ai-canvas", "failed", "failed"),
    ("ai-canvas", "counts", "counts"),
    ("ai-canvas-note", "children", "canvas_note"),
    ("ai-beam", "active", "running"),
    ("agent-status", "children", "status"),
    ("ai-findings", "children", "findings"),
    ("ai-why", "children", "why"),
    ("agent-proposed", "children", "proposed"),
    ("ai-scores", "children", "scores"),
]


def register(app, client: ApiClient) -> None:
    register_inspector(app, client, "ai")
    register_citations(app, client, "ai-cite")

    @app.callback(
        Output("agent-requirement", "options"),
        # Fires when the page mounts too, after the capture picker takes back its remembered choice.
        Input("agent-capture", "value"),
        State("ai-requirements", "data"),
        State("ai-capture-protocols", "data"),
    )
    def use_cases(capture_id, requirements, protocols):
        return use_case_options(requirements or [], protocols, capture_id)

    @app.callback(
        Output("agent-history", "options"),
        Output("alert", "children", allow_duplicate=True),
        Input("agent-capture", "value"),
        Input("agent-run-id", "data"),
        prevent_initial_call=True,
    )
    def history(capture_id, _run_id):
        if not capture_id:
            return [], no_update
        runs, alert = _guarded(lambda: client.agent_runs(capture_id))
        return (no_update, alert) if alert else (history_options(runs), no_update)

    @app.callback(
        # `href`, not `pathname`: a run's URL drops the query string that preselected the page.
        Output("ai-url", "href"),
        Output("alert", "children", allow_duplicate=True),
        Output("wizard", "data", allow_duplicate=True),
        Input("agent-run", "n_clicks"),
        State("agent-capture", "value"),
        State("agent-requirement", "value"),
        State("agent-model", "value"),
        State("agent-think", "value"),
        State("agent-observer-budget", "value"),
        State("agent-critic", "value"),
        State("wizard", "data"),
        prevent_initial_call=True,
    )
    def run_agent(clicks, capture_id, requirement_id, model, think, budget, critic, wizard):
        if not clicks:
            return no_update, no_update, no_update
        run_id, alert = agent.start(client, capture_id, requirement_id, model, bool(think), budget, critic)
        if alert:
            return no_update, alert, no_update
        # A guided check records the run, so the banner's Next step turns on. A run that fails at once, such as one
        # for a model that isn't reachable, can end before the page follows it, so record its status as it is now.
        run, _ = _guarded(lambda: client.agent_run(run_id))
        status, error = (run["status"], run.get("error")) if run else ("running", None)
        return run_url(run_id), None, record_run(wizard, capture_id, requirement_id, run_id, status, error)

    @app.callback(
        Output("ai-url", "href", allow_duplicate=True),
        Output("wizard", "data", allow_duplicate=True),
        Input("agent-history", "value"),
        State("wizard", "data"),
        prevent_initial_call=True,
    )
    def replay(run_id, wizard):
        return replay_run(client, wizard, run_id)

    @app.callback(
        Output("agent-stopping", "data"),
        Output("alert", "children", allow_duplicate=True),
        Input("agent-stop", "n_clicks"),
        State("agent-run-id", "data"),
        prevent_initial_call=True,
    )
    def stop(_clicks, run_id):
        if not _clicked():
            return no_update, no_update
        stopping, alert = agent.stop_run(client, run_id)
        return stopping, alert or no_update

    @app.callback(
        Output("agent-tick", "data"),
        Output("alert", "children", allow_duplicate=True),
        Input({"type": "agent-rule-action", "action": ALL, "rule": ALL, "version": ALL}, "n_clicks"),
        State("agent-tick", "data"),
        prevent_initial_call=True,
    )
    def act_on_rule(_clicks, tick):
        if not _clicked():
            return no_update, no_update
        target = ctx.triggered_id
        alert = agent.rule_action(client, target["action"], target["rule"], target["version"])
        # The Rules page fetches when it opens, so it shows the new status without a refresh.
        return tick + 1, alert or no_update

    @app.callback(
        Output("ai-selected", "data"),
        Input({"type": "ai-finding", "index": ALL}, "n_clicks"),
        prevent_initial_call=True,
    )
    def select_finding(_clicks):
        if not _clicked():
            return no_update
        return ctx.triggered_id["index"]

    @app.callback(Output("ai-component", "children"), Input("ai-canvas", "selected"), prevent_initial_call=True)
    def show_component(component):
        return component_card(component)

    @app.callback(
        *(Output(ident, prop) for ident, prop, _ in _RUN_OUTPUTS),
        Output("agent-poll", "disabled"),
        Output("agent-run", "disabled"),
        Output("agent-stop", "disabled"),
        Output("agent-run-outcome", "data"),
        Output("alert", "children", allow_duplicate=True),
        Input("agent-run-id", "data"),
        Input("agent-poll", "n_intervals"),
        Input("agent-tick", "data"),
        Input("agent-stopping", "data"),
        Input("ai-selected", "data"),
        # Selecting a component on the canvas filters the timeline; selecting it again clears `selected`.
        Input("ai-canvas", "selected"),
        State("ai-requirements", "data"),
        State("agent-run-outcome", "data"),
        prevent_initial_call=True,
    )
    def show_run(run_id, _n, _tick, stopping, selected, component, requirements, outcome):
        """Updates the props of the page's components; it never rebuilds them."""
        nothing = (no_update,) * (len(_RUN_OUTPUTS) + 4)
        if not run_id:
            return *nothing, no_update
        run, alert = _guarded(lambda: client.agent_run(run_id))
        if alert:
            return *nothing, alert
        state = run_state(run, requirements or [], selected or 0, stopping, component=component)
        running = state["running"]
        # The outcome changes once or twice a run, so the guided banner doesn't update on every poll.
        latest = run_outcome(run)
        return (
            *(state[key] for _, _, key in _RUN_OUTPUTS),
            not running,
            running,
            not running,
            no_update if latest == outcome else latest,
            no_update,
        )

    @app.callback(
        Output("wizard", "data", allow_duplicate=True),
        Input("agent-run-outcome", "data"),
        State("wizard", "data"),
        prevent_initial_call="initial_duplicate",
    )
    def follow_run(outcome, wizard):
        """Records the run's outcome in a guided check, so its banner says when the run failed or finished."""
        return record_run_status(wizard, outcome) if outcome else no_update
