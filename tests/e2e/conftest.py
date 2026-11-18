"""Browser fixtures: the API and the Dash dev server in threads, and a Chromium page that fails on any error.

The servers run once per session over a temporary Postgres schema, with the scripted demo model. Each test gets a fresh
browser context, so the wizard's session storage starts empty.
"""

import os
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from playwright.sync_api import expect
from psycopg.conninfo import make_conninfo
from werkzeug.serving import make_server

from janett_ai.api.app import create_app
from janett_ai.core.chunks import index_chunks
from janett_ai.core.db import conninfo_from_env
from janett_ai.core.embeddings import HashEmbedder, embed_pending
from janett_ai.core.provider import FakeProvider
from janett_ai.core.store import Store
from janett_ai.ui.app import create_dash
from janett_ai.ui.client import ApiClient
from tests.conftest import _create_schema, _drop_schema

API_KEY = "e2e-secret"
# Invented text that stands in for the licensed DIS standard, so scripted DIS runs have a passage to cite.
# It shares a word with every DIS seed rule title, because the scripted run searches by title.
INVENTED_DIS_PAGE = (
    "Invented test text: each protocol unit keeps one version, a nonzero exercise number, a family that matches "
    "its type, a declared length that matches the datagram, and one source for each site, application, and entity."
)

# The class names Dash's dev tools use for the error count and the error popup.
DASH_ERRORS = ".dash-debug-menu__error-count, .dash-fe-error-item"


def pytest_collection_modifyitems(items):
    here = Path(__file__).parent
    for item in items:
        if here in Path(item.fspath).parents:
            item.add_marker(pytest.mark.e2e)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_until_up(url: str, headers: dict | None = None) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            httpx.get(url, headers=headers, timeout=2)
            return
        except httpx.HTTPError:
            time.sleep(0.1)
    raise RuntimeError(f"{url} didn't start")


@pytest.fixture(scope="session")
def e2e_store(pg_conninfo):
    """The store behind the e2e API, over a temporary schema, so a test can seed it. It has no standard requirements."""
    os.environ["JANETT_SCRIPTED_MODEL"] = "1"
    schema = _create_schema(pg_conninfo)
    # The API reads its database from the environment, as the deployed service does.
    os.environ["JANETT_DATABASE_URL"] = make_conninfo(pg_conninfo, options=f"-c search_path={schema},extensions")
    store = Store(conninfo_from_env())
    yield store
    store.close()
    _drop_schema(pg_conninfo, schema)
    os.environ.pop("JANETT_DATABASE_URL", None)
    os.environ.pop("JANETT_SCRIPTED_MODEL", None)


@pytest.fixture(scope="session")
def api_url(e2e_store):
    store = e2e_store
    store.replace_spec_pages([(1, INVENTED_DIS_PAGE)], "dis")
    index_chunks(store, "dis")
    embedder = HashEmbedder()
    embed_pending(store, embedder, "dis")
    app = create_app(store, FakeProvider([]), API_KEY, set(), embedder=embedder)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, name="e2e-api", daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    _wait_until_up(f"{url}/health", {"X-API-Key": API_KEY})
    yield url
    server.should_exit = True
    thread.join(10)


@pytest.fixture(scope="session")
def ui_url(api_url):
    """Serves the Dash app with debug on, so the dev tools show callback errors in the page."""
    dash_app = create_dash(ApiClient(api_url, API_KEY))
    dash_app.enable_dev_tools(debug=True, dev_tools_hot_reload=False)
    port = _free_port()
    server = make_server("127.0.0.1", port, dash_app.server, threaded=True)
    thread = threading.Thread(target=server.serve_forever, name="e2e-ui", daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    _wait_until_up(url)
    yield url
    server.shutdown()
    thread.join(10)


def chromium_path(bundled: str, env: dict) -> str:
    """Picks the Chromium to launch: Playwright's own when it's installed, otherwise `JANETT_CHROMIUM`.

    Fails with a message that says how to get one when neither exists.
    """
    if Path(bundled).exists():
        return bundled
    custom = env.get("JANETT_CHROMIUM")
    if custom and Path(custom).exists():
        return custom
    where = f"JANETT_CHROMIUM={custom} doesn't exist" if custom else "JANETT_CHROMIUM isn't set"
    pytest.fail(
        f"No Chromium for the browser tests: Playwright's isn't installed at {bundled}, and {where}."
        " Run `uv run playwright install chromium`, or set JANETT_CHROMIUM to a Chromium executable.",
        pytrace=False,
    )


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        executable = chromium_path(playwright.chromium.executable_path, os.environ)
        browser = playwright.chromium.launch(executable_path=executable)
        yield browser
        browser.close()


@pytest.fixture
def context_options():
    """Options for the test's browser context. A test overrides this fixture to change them."""
    return {}


@pytest.fixture
def theme():
    """The app theme the page opens in: "dark", the default, or "light". A test parametrizes it to change it."""
    return "dark"


# Dash's local store keeps the theme as JSON, so this runs before the page's own theme script reads it.
_STORE_THEME = 'try { localStorage.setItem("theme", JSON.stringify("%s")); } catch (e) {}'


@pytest.fixture
def page(browser, ui_url, context_options, theme):
    """A page at the UI's home. The test fails on any console error or warning, page error, or Dash error."""
    context = browser.new_context(
        base_url=ui_url, viewport={"width": 1440, "height": 960}, color_scheme=theme, **context_options
    )
    if theme != "dark":
        context.add_init_script(_STORE_THEME % theme)
    page = context.new_page()
    problems: list[str] = []
    page.on(
        "console",
        lambda msg: problems.append(f"console {msg.type}: {msg.text}") if msg.type in ("error", "warning") else None,
    )
    page.on("pageerror", lambda exc: problems.append(f"page error: {exc}"))
    page.goto("/")
    expect(page.locator("html")).to_have_attribute("data-theme", theme)
    yield page
    if not page.is_closed():
        assert_no_dash_errors(page)
    context.close()
    assert problems == []


@pytest.fixture(autouse=True)
def no_run_outlives_its_test(api_url):
    """Waits after each test until no agent run is still going, so the next test can start one.

    The timeline shows "Finished" when the controller ends, but the observer and critic keep the run going after
    that, and the API allows one run at a time.
    """
    yield
    deadline = time.monotonic() + 60
    while True:
        runs = httpx.get(f"{api_url}/agent-runs", headers={"X-API-Key": API_KEY}, timeout=5).json()
        running = [run["id"] for run in runs if run["status"] == "running"]
        if not running:
            return
        assert time.monotonic() < deadline, f"agent runs {running} are still running after the test"
        time.sleep(0.2)


def assert_no_dash_errors(page) -> None:
    """Fails when the dev tools show a callback or front-end error."""
    errors = page.locator(DASH_ERRORS)
    assert errors.count() == 0, errors.all_inner_texts()


def select_row(page, packet: int, grid: str = "manual-grid") -> None:
    """Selects a grid row by its checkbox. A click elsewhere on a Manual review row opens the packet popup (D81)."""
    page.locator(f'#{grid} .ag-row[row-id="{packet}"] [col-id="ag-Grid-SelectionColumn"] input').first.click()


def open_row(page, packet: int, column: str = "src", grid: str = "manual-grid") -> None:
    """Opens a Manual review row's packet popup with a click on one of its cells."""
    page.locator(f'#{grid} .ag-center-cols-container .ag-row[row-id="{packet}"] [col-id="{column}"]').click()
