"""Helpers shared by every screen: styles, the shared alert, and API-call guards."""

from collections.abc import Callable
from urllib.parse import quote

from dash import ctx, html, no_update

from janett_ai.ui.client import ApiError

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


def page_of(pathname: str | None) -> str:
    """Names the page that `pathname` opens: "home" for `/`, "ai" for `/ai` and `/runs/<id>`, otherwise the first segment."""
    first = (pathname or "/").strip("/").split("/", 1)[0]
    if first == "":
        return "home"
    return "ai" if first == "runs" else first


def query_int(value: str | None) -> int | None:
    """Reads a whole number from a query string value, or None when it isn't one."""
    return int(value) if value is not None and str(value).isdigit() else None


def _clicked() -> bool:
    """True when the triggering button was really clicked, not just created."""
    return bool(ctx.triggered and ctx.triggered[0]["value"])


# The modern look: Tailwind classes that the shell and the new pages share.

CARD = "rounded-xl border border-line bg-surface shadow-sm shadow-black/5"
SECTION_TITLE = "text-sm font-semibold text-fg"
SECTION_HINT = "text-xs text-muted"
LABEL = "mb-1.5 block text-xs font-medium text-muted"
BUTTON = (
    "inline-flex items-center justify-center gap-1.5 rounded-lg border border-line bg-surface px-3 py-1.5"
    " text-sm font-medium text-fg shadow-sm transition-colors hover:bg-raised"
    " focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-violet-500"
    " disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-surface"
)
BUTTON_PRIMARY = (
    "inline-flex items-center justify-center gap-1.5 rounded-lg bg-violet-600 px-3 py-1.5 text-sm font-medium"
    " text-white shadow-sm transition-colors hover:bg-violet-500"
    " focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-violet-500"
    " disabled:cursor-not-allowed disabled:bg-zinc-500/30 disabled:text-muted"
)

# Mirrors frontend/src/lib/actors.ts, so badges in Python match the components' badges.
_ACTOR_CLASSES = {
    "ai": "border-violet-300 dark:border-violet-500/40 bg-violet-500/10 text-violet-700 dark:text-violet-300",
    "code": "border-sky-500/40 bg-sky-500/10 text-sky-700 dark:text-sky-300",
    "human": "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    "data": "border-line bg-raised text-muted",
}
_LABEL_ACTORS = {"AI proposes": "ai", "Code decides": "code", "You approve": "human", "Input": "data"}


def actor_badge(label: str) -> html.Span:
    """Builds the badge for an actor label such as "AI proposes"."""
    actor = _LABEL_ACTORS.get(label, "data")
    return html.Span(
        label,
        className="inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-xs font-medium "
        + _ACTOR_CLASSES[actor],
    )


# Line icons drawn for Janett AI on a 24-unit grid. A CSS mask paints them in the text color.
_ICONS = {
    "home": '<path d="M4 10.5L12 4l8 6.5V20h-5.5v-6h-5v6H4z"/>',
    "new": '<circle cx="12" cy="12" r="9"/><path d="M12 8v8M8 12h8"/>',
    "captures": '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
    "manual": '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    "ai": '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/>'
    '<path d="M19 15l.7 1.8 1.8.7-1.8.7L19 20l-.7-1.8-1.8-.7 1.8-.7z"/>',
    "compare": '<rect x="3" y="4" width="7" height="16" rx="1.5"/><rect x="14" y="4" width="7" height="16" rx="1.5"/>',
    "skills": '<path d="M5 4.5A1.5 1.5 0 0 1 6.5 3H19v15H6.5A1.5 1.5 0 0 0 5 19.5z"/><path d="M5 19.5A1.5 1.5 0 0 0 6.5 21H19"/>',
    "rules": '<path d="M12 3l8 3v6c0 4.6-3.3 7.9-8 9-4.7-1.1-8-4.4-8-9V6z"/><path d="M8.5 12l2.5 2.5 4.5-5"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4'
    'M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    "moon": '<path d="M20.5 14.5A8.5 8.5 0 1 1 9.5 3.5a6.5 6.5 0 0 0 11 11z"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="2"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    "arrow": '<path d="M5 12h14M13 6l6 6-6 6"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 7.5v.5"/>',
}


def icon(name: str, className: str = "size-4") -> html.Span:
    """Draws a line icon in the current text color."""
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="black" '
        f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{_ICONS[name]}</svg>'
    )
    mask = f'url("data:image/svg+xml;utf8,{quote(svg)}") center / contain no-repeat'
    return html.Span(
        className=f"inline-block shrink-0 bg-current {className}",
        style={"mask": mask, "WebkitMask": mask},
        **{"aria-hidden": "true"},
    )
