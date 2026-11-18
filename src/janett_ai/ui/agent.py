"""Helpers for the AI Enabler page: the run's status line and the calls that start, stop, and act on runs.

The page itself is `janett_ai.ui.pages.ai`.
"""

from datetime import UTC, datetime

from dash import html, no_update

from janett_ai.core.agent.loop import MAX_STEPS
from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import _guarded, error_alert

# The limits of the run settings, which the API enforces too.
DEFAULT_OBSERVER_BUDGET, MAX_OBSERVER_BUDGET = 8, 50
NO_CHOICE = "Choose a capture, a requirement, and a model first."
NO_RUN = "Choose a run first."
STOPPING = "Stopping… (takes effect after the current step)"
RERUN = "rerun_observer"


# Pure helpers


def _elapsed(created: str, now: datetime) -> int:
    start = datetime.strptime(created, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    return max(0, round((now - start).total_seconds()))


def status_line(run: dict, now: datetime | None = None, stopping: bool = False) -> str:
    """Summarizes the run's status.

    `now` is the clock for a running run's elapsed time. `stopping` is true after
    **Stop** succeeds, and shows until the run ends.
    """
    status = run["status"]
    if status == "running" and stopping:
        return STOPPING
    if status == "running":
        # The 15-step limit applies to each round, so the count restarts when a round begins.
        controller = [s for s in run.get("steps") or [] if s.get("role", "controller") == "controller"]
        latest = max((s.get("round", 1) for s in controller), default=1)
        elapsed = _elapsed(run["created"], now or datetime.now(UTC))
        # A rerun_observer round takes no controller steps: only BAU reviews the disputed packets again.
        if any(
            s["kind"] == "round" and s.get("round") == latest and (s.get("content") or {}).get("action") == RERUN
            for s in controller
        ):
            return f"Running: round {latest}, BAU reviews the disputed packets again · {elapsed} s"
        step = sum(1 for s in controller if s["kind"] == "model" and s.get("round", 1) == latest)
        return f"Running: step {step} of {MAX_STEPS} · {elapsed} s"
    if status == "done":
        count = len(run.get("findings") or [])
        return f"Done in {round(run.get('seconds') or 0)} s · {count} {'finding' if count == 1 else 'findings'}"
    return f"{status.capitalize()}: {run.get('error') or 'no details'}"


def _bounded(value: object, low: int, high: int, default: int) -> int:
    """Returns `value` as an integer between `low` and `high`, or `default` for a blank or unreadable field."""
    try:
        return min(max(int(value), low), high)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def start(
    client: ApiClient,
    capture_id: int | None,
    requirement_id: str | None,
    model: str | None,
    think: bool,
    observer_budget: object = DEFAULT_OBSERVER_BUDGET,
    critic: str | None = "auto",
) -> tuple[int | None, html.Div | None]:
    """Starts a run; returns its ID, or no ID and an alert.

    A blank or out-of-range `observer_budget` becomes the default or the nearest limit, and a blank `critic` becomes
    "auto". Rounds are automatic, so the form doesn't set them.
    """
    if not (capture_id and requirement_id and model):
        return None, error_alert(NO_CHOICE)
    settings = {
        "observer_budget": _bounded(observer_budget, 0, MAX_OBSERVER_BUDGET, DEFAULT_OBSERVER_BUDGET),
        "critic": critic or "auto",
    }
    run, alert = _guarded(lambda: client.start_agent(capture_id, requirement_id, model, think, **settings))
    return (None, alert) if alert else (run["id"], None)


def stop_run(client: ApiClient, run_id: int | None) -> tuple[int | object, html.Div | None]:
    """Asks the run to stop; returns the run ID to mark as stopping, or `no_update` and an alert."""
    if not run_id:
        return no_update, error_alert(NO_RUN)
    _, alert = _guarded(lambda: client.stop_agent(run_id))
    return (no_update, alert) if alert else (run_id, None)


def rule_action(client: ApiClient, action: str, rule_id: str, version: int) -> html.Div | None:
    """Reviews or approves a proposed rule; returns an alert when the API refuses."""
    call = client.review if action == "review" else client.approve
    _, alert = _guarded(lambda: call(rule_id, version))
    return alert
