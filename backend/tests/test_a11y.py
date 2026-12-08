"""AC-15: a keyboard and screen-reader user can complete the mission.

The criterion is behavioural, and the behavioural proof is ``tests/e2e/primary_journey.py``: it
finishes the first half of the journey with the keyboard alone, moves focus off the body on Tab,
repeats the journey at 390 px, and runs axe on the three screens a reader spends time on (one
serious violation fails it).

This file is the structural half, and it reads the page the server actually ships. It used to
parse ``el("tag", …)`` calls out of the vanilla script; the client is now a built React bundle
with hashed assets, so that parser could only ever prove something about source text. Instead it
starts the app, loads ``/`` in Chromium and judges the rendered DOM: the status region a screen
reader hears, the skip link as the first thing Tab reaches, a ``<main>`` landmark, every control
on the screen natively focusable, a submit-type button rather than a div, no positive tabindex, a
visible focus ring, and an accessible name on every field. A page that fails to render at all
(e.g. a mount element that does not exist) fails here first, with the browser's own error text.
"""

from __future__ import annotations

import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from playwright.sync_api import Page, sync_playwright

BACKEND = Path(__file__).resolve().parents[1]

FOCUSABLE = "button, a[href], input, select, textarea, summary"
FIELDS = "input, select, textarea"


@dataclass
class Loaded:
    page: Page
    errors: list[str] = field(default_factory=list)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def base() -> Iterator[str]:
    port = free_port()
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "shopping_agent.api.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=BACKEND,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        else:
            pytest.fail("the app did not start, so the served page could not be checked")
        yield f"http://127.0.0.1:{port}"
    finally:
        process.terminate()
        process.wait(timeout=15)


@pytest.fixture(scope="module")
def loaded(base: str) -> Iterator[Loaded]:
    with sync_playwright() as play:
        browser = play.chromium.launch()
        context = browser.new_context(viewport={"width": 1100, "height": 900})
        page = context.new_page()
        carnet = Loaded(page=page)
        page.on("pageerror", lambda error: carnet.errors.append(str(error)))
        page.goto(base, wait_until="load")
        page.wait_for_selector("main#main", timeout=10_000)
        yield carnet
        browser.close()


def test_ac_15_shell_renders_the_landmarks(loaded: Loaded) -> None:
    page = loaded.page
    assert loaded.errors == [], f"the page raised {loaded.errors}"
    assert page.locator("main#main").count() == 1, "one main landmark"
    assert page.locator("main#main").get_attribute("tabindex") == "-1"
    assert page.locator("#live[role='status'][aria-live='polite']").count() == 1, "one polite status region"
    assert page.locator("h1, h2").count() > 0, "the first screen has a heading"

    page.keyboard.press("Tab")
    first = page.evaluate(
        "() => { const a = document.activeElement;"
        " return a ? [a.tagName, a.getAttribute('href'), a.textContent] : null }"
    )
    assert first is not None, "Tab moved focus off the body"
    assert first[1] == "#main", f"the first thing Tab reaches is the skip link, not {first}"


def test_every_control_is_reachable_by_keyboard(loaded: Loaded) -> None:
    page = loaded.page
    positive = page.evaluate(
        "() => [...document.querySelectorAll('[tabindex]')]"
        ".map((node) => Number(node.getAttribute('tabindex')))"
        ".filter((value) => value > 0)"
    )
    assert positive == [], f"positive tabindex reorders the keyboard: {positive}"

    controls = page.evaluate(
        """(selector) => [...document.querySelectorAll(selector)].map((node) => ({
            tag: node.tagName.toLowerCase(),
            type: node.getAttribute("type"),
            role: node.getAttribute("role"),
            name: (node.getAttribute("aria-label") || node.textContent || "").trim().slice(0, 40),
            focusable: node.tabIndex >= 0,
        }))""",
        FOCUSABLE,
    )
    assert controls, "the first screen has at least one control"
    unfocusable = [row for row in controls if not row["focusable"]]
    assert unfocusable == [], f"controls the keyboard cannot reach: {unfocusable}"
    typed = [
        row for row in controls if row["tag"] == "button" and row["type"] != "button" and row["type"] != "submit"
    ]
    assert typed == [], f"a button with no type submits its form or nothing: {typed}"


def test_every_field_has_an_accessible_name(loaded: Loaded) -> None:
    page = loaded.page
    unnamed = page.evaluate(
        """(selector) => [...document.querySelectorAll(selector)]
            .filter((node) => !(
                node.getAttribute("aria-label") ||
                node.getAttribute("aria-labelledby") ||
                node.getAttribute("title") ||
                (node.id && document.querySelector(`label[for="${CSS.escape(node.id)}"]`)) ||
                node.closest("label")
            ))
            .map((node) => node.outerHTML.slice(0, 80))""",
        FIELDS,
    )
    assert unnamed == [], f"fields a screen reader cannot name: {unnamed}"


def test_focus_is_visible(loaded: Loaded) -> None:
    page = loaded.page
    ring = page.evaluate(
        """() => {
            const link = document.querySelector('a[href="#main"]');
            if (!link) return null;
            link.focus();
            const style = getComputedStyle(link);
            const target = document.querySelector("main#main");
            return {outline: style.outlineStyle + " " + style.outlineWidth, shadow: style.boxShadow,
                    mainFocused: document.activeElement === target};
        }"""
    )
    assert ring is not None, "the skip link exists"
    assert ring["outline"].split(" ")[0] != "none" or ring["shadow"] != "none", (
        f"the skip link shows no focus ring: {ring}"
    )
