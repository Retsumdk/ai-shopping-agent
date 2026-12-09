"""D-105: the demo a stranger opens is the artefact that answers.

``test_demo_bridge.py`` drives the engine in Python, so it can never see the page: on 645e63b
it passed while the published bundle shipped without its boot script and every action in the
browser answered 501. The build wrote the rewritten shell (Pyodide loader + ``/boot.js``) and
then the static-tree copy put the un-injected shell back over it.

So this file judges the build output two ways. The structural one is free and always runs: the
shell the build writes loads ``boot.js`` and the Pyodide loader ahead of the app bundle. The
behavioural one serves the built directory the way GitHub Pages would and completes one request
in Chromium — press the brief's example, answer the question, read the market overview — failing
on any page error, any console error, or any request that leaves for ``/api/`` (the engine
answers in the tab, so a network call means the boot script never patched ``fetch``).
"""

from __future__ import annotations

import functools
import http.server
import importlib.util
import socketserver
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

BACKEND = Path(__file__).resolve().parents[1]


def _build_module() -> Any:
    """``demo/build.py`` by path: it is a script with a ``__main__``, not an importable package."""
    spec = importlib.util.spec_from_file_location("demo_build", BACKEND / "demo" / "build.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build the demo into a throwaway directory — the same ``build()`` the deployment runs."""
    module = _build_module()
    dist = tmp_path_factory.mktemp("demo") / "dist"
    original = module.DIST
    module.DIST = dist
    try:
        module.build()
    finally:
        module.DIST = original
    return dist


@pytest.fixture(scope="module")
def served(built: Path) -> Iterator[str]:
    """Serve the built directory over HTTP, as the static host serves the published demo."""

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:  # noqa: ANN401 - stdlib signature
            pass

    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(built)))
    port = int(httpd.server_address[1])
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_the_built_shell_loads_the_boot_script_before_the_app(built: Path) -> None:
    html = (built / "index.html").read_text(encoding="utf-8")
    assert "/boot.js" in html, (
        "the built shell has no /boot.js — the static-tree copy overwrote the rewritten shell, "
        "so every action in the demo reaches the static host and answers 501"
    )
    assert "cdn.jsdelivr.net/pyodide" in html, "the built shell loads the app without the Pyodide loader"
    assert html.index("/boot.js") < html.index('type="module"'), (
        "the boot script must run before the app bundle, or the app's first fetch is already away"
    )
    assert (built / "boot.js").is_file(), "boot.js is referenced but not shipped"
    assert (built / "py.zip").is_file(), "the engine bundle is referenced but not shipped"


def test_the_built_demo_completes_one_request_in_the_browser(served: str) -> None:
    sync_api = pytest.importorskip("playwright.sync_api", reason="Playwright is not installed")
    sync_playwright = sync_api.sync_playwright

    seen: list[str] = []
    errors: list[str] = []

    with sync_playwright() as play:
        try:
            browser = play.chromium.launch()
        except Exception as error:  # noqa: BLE001 - a missing browser is a skip, not a product defect
            pytest.skip(f"no Chromium for Playwright (python -m playwright install chromium): {error}")
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.on("pageerror", lambda error: errors.append(f"pageerror: {error}"))
            page.on(
                "console",
                lambda message: (
                    errors.append(f"console.{message.type}: {message.text}") if message.type == "error" else None
                ),
            )
            page.on("request", lambda request: seen.append(request.url) if "/api/" in request.url else None)

            page.goto(served + "/", wait_until="load")
            # boot.js removes its own note only after the engine is unpacked and answering.
            page.wait_for_selector("#boot-note", state="detached", timeout=240_000)

            page.get_by_role("button", name="Use the example from the brief").click()
            page.get_by_role("button", name="Research this").click()
            page.get_by_role("heading", name="A few things the request did not say").wait_for(timeout=120_000)

            selects = page.locator("form select")
            for index in range(selects.count()):
                selects.nth(index).select_option("__decide")
            page.get_by_role("button", name="Continue to the shops").click()

            page.get_by_role("heading", name="The market, before any recommendation").wait_for(timeout=120_000)
            overview = page.locator("main").inner_text()
        finally:
            browser.close()

    assert seen == [], f"the demo called the network instead of its in-tab engine: {seen}"
    assert errors == [], f"the built page reported errors: {errors}"
    assert "distinct options" in overview, "the market overview did not render its counts"
    assert "What the sample costs" in overview, "the market overview did not render its price spread"


def test_a_second_build_into_the_published_directory_keeps_its_boot_script() -> None:
    """The published ``demo/dist`` is the artefact that ships; a build there must be right too."""
    published = BACKEND / "demo" / "dist"
    module = _build_module()
    original = module.DIST
    try:
        module.build()
    finally:
        module.DIST = original
    html = (published / "index.html").read_text(encoding="utf-8")
    assert "/boot.js" in html
    assert "cdn.jsdelivr.net/pyodide" in html
    assert (published / "boot.js").is_file()
