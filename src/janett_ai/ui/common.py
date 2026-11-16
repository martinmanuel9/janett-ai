"""Helpers shared by every screen: styles, the shared alert, and API-call guards."""

from collections.abc import Callable

from dash import ctx, html, no_update

from janett_ai.ui.client import ApiError

_TAB_STYLE = {"padding": "16px 0"}
_MUTED = {"color": "#555", "margin": "4px 0"}
_CELL = {"textAlign": "left", "padding": "6px 10px", "fontFamily": "sans-serif", "whiteSpace": "normal"}
_FAIL_ROW = {"if": {"filter_query": "{outcome} = fail"}, "backgroundColor": "#fde8e8", "color": "#8a1c1c"}
_ERROR_ROW = {"if": {"filter_query": "{outcome} = error"}, "backgroundColor": "#fff4d6", "color": "#6b4a00"}


def error_alert(message: str) -> html.Div:
    """Builds a dismissible alert that shows an API error."""
    return html.Div(
        [
            html.Span(message),
            html.Button("Dismiss", id="alert-dismiss", n_clicks=0, style={"marginLeft": "16px"}),
        ],
        role="alert",
        style={"background": "#fde8e8", "border": "1px solid #e0a0a0", "padding": "10px 14px", "margin": "12px 0"},
    )


def _guarded(fn: Callable[[], object]) -> tuple[object, html.Div | None]:
    """Runs `fn`; returns `(result, None)`, or `(None, alert)` when the API raises."""
    try:
        return fn(), None
    except ApiError as exc:
        return None, error_alert(exc.message)


def _render(view: Callable[[], object]) -> tuple[object, html.Div | None]:
    """Renders a view into `(body, alert)`: on an API error the body is left alone and the alert is set."""
    body, alert = _guarded(view)
    return (body, no_update) if alert is None else (no_update, alert)


def _field(label: str, control) -> html.Div:
    return html.Div([html.Label(label), control], style={"margin": "8px 0"})


def _clicked() -> bool:
    """True when the triggering button was really clicked, not just created."""
    return bool(ctx.triggered and ctx.triggered[0]["value"])
