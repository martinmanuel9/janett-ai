"""The New check page: shows the chosen capture and use case, and leads to Manual review or AI analysis.

It reads `capture`, `usecase`, and `step` from the query string, the way **Try it** on Home opens it.
"""

from dash import dcc, html

from janett_ai.ui.client import ApiClient
from janett_ai.ui.common import BUTTON, BUTTON_PRIMARY, CARD, _guarded, icon
from janett_ai.ui.pages.ai_views import empty_note

NOTHING_CHOSEN = "Try a hello world on Home, or choose a capture and a use case on Manual review or AI analysis."


def _fact(label: str, value: str) -> html.Div:
    return html.Div(
        [
            html.Dt(label, className="text-xs font-medium text-muted"),
            html.Dd(value, className="mt-0.5 text-sm font-medium text-fg"),
        ]
    )


def _choice(captures: list[dict], requirements: list[dict], capture: str | None, usecase: str | None) -> html.Dl:
    found = next((c for c in captures if str(c["id"]) == str(capture)), None)
    if capture is None:
        capture_text = "Not chosen"
    elif found is None:
        capture_text = f"No capture {capture}"
    else:
        capture_text = f"{found['id']}: {found['name']}"
    requirement = next((r for r in requirements if r["id"] == usecase), None)
    if usecase is None:
        usecase_text = "Not chosen"
    else:
        usecase_text = f"{usecase}  {requirement['title']}" if requirement else f"No use case {usecase}"
    return html.Dl(
        [_fact("Capture", capture_text), _fact("Use case", usecase_text)], className="grid gap-4 sm:grid-cols-2"
    )


def _option(title: str, text: str, href: str, label: str, primary: bool) -> html.Div:
    return html.Div(
        [
            html.H2(title, className="text-sm font-semibold text-fg"),
            html.P(text, className="mt-1 flex-1 text-sm text-muted"),
            dcc.Link(
                [label, icon("arrow", "size-3.5")],
                href=href,
                className=("mt-4 self-start " + (BUTTON_PRIMARY if primary else BUTTON)),
            ),
        ],
        className=f"{CARD} flex flex-col p-5",
    )


def layout(
    client: ApiClient, capture: str | None = None, usecase: str | None = None, step: str | None = None, **_query
) -> html.Div:
    captures, capture_alert = _guarded(client.captures)
    requirements, requirement_alert = _guarded(client.requirements)
    alerts = [a for a in (capture_alert, requirement_alert) if a is not None]
    if capture is None and usecase is None:
        chosen = empty_note(NOTHING_CHOSEN)
    else:
        chosen = html.Div(
            [
                html.H2("Your check", className="text-sm font-semibold text-fg"),
                html.Div(_choice(captures or [], requirements or [], capture, usecase), className="mt-4"),
                html.P("Choose the same capture and use case on the next page.", className="mt-4 text-xs text-muted"),
            ],
            className=f"{CARD} p-5",
        )
    return html.Div(
        [
            *alerts,
            html.Div(
                [
                    html.H1("New check", className="text-2xl font-semibold tracking-tight text-fg"),
                    html.P("Choose how to check the capture.", className="mt-1 max-w-2xl text-sm text-muted"),
                ]
            ),
            chosen,
            html.Div(
                [
                    _option(
                        "Review by hand",
                        "Go through the packets yourself and flag the ones that break the use case.",
                        "/manual",
                        "Open Manual review",
                        primary=False,
                    ),
                    _option(
                        "Analyze with the AI agent",
                        "The agent investigates the capture and proposes rules. Code runs them only after you approve.",
                        "/ai",
                        "Open AI analysis",
                        primary=True,
                    ),
                ],
                className="grid gap-4 md:grid-cols-2",
            ),
        ],
        className="flex flex-col gap-6",
    )
