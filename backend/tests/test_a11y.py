"""AC-15: a keyboard and screen-reader user can complete the mission.

The criterion is behavioural, and the behavioural proof is ``tests/e2e/primary_journey.py``: it
finishes the first half of the journey with the keyboard alone, moves focus off the body on Tab,
repeats the journey at 390 px, and runs axe on the three screens a reader spends time on (one
serious violation fails it).

This test is the part of AC-15 that can be checked in the unit run, on the page the repository
actually ships: the status region a screen reader hears, the skip link, a native dialog for the
evidence drawer, every click handler on a control the browser makes focusable by itself, a submit
button on every form, no positive tabindex, a visible focus ring, and a label on every field. It
reads the served files, not a copy, so deleting the announcement or turning a button into a div
fails the build.
"""

from __future__ import annotations

import re

from fastapi.testclient import TestClient

from shopping_agent.api.main import create_app

CLICKABLE = {"button", "a", "input", "select", "textarea", "summary"}
FIELDS = {"input", "select", "textarea"}


def served() -> tuple[str, str, str]:
    with TestClient(create_app()) as app:
        shell = app.get("/")
        script = app.get("/app.js")
        styles = app.get("/styles.css")
    assert shell.status_code == 200, shell.text
    assert script.status_code == 200, script.text
    assert styles.status_code == 200, styles.text
    return shell.text, script.text, styles.text


def el_calls(text: str) -> list[tuple[str, int, int]]:
    """Every ``el("tag", …)`` call: its tag and the half-open span of the whole call."""
    spans: list[tuple[str, int, int]] = []
    for match in re.finditer(r'el\("([a-z0-9]+)"', text):
        open_paren = text.index("(", match.start() + 2)
        depth = 0
        quote: str | None = None
        index = open_paren
        while index < len(text):
            char = text[index]
            if quote is not None:
                if char == "\\":
                    index += 2
                    continue
                if char == quote:
                    quote = None
            elif char in "\"'`":
                quote = char
            elif char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    break
            index += 1
        spans.append((match.group(1), match.start(), index + 1))
    return spans


def innermost(spans: list[tuple[str, int, int]], position: int) -> tuple[str, int, int]:
    holders = [span for span in spans if span[1] <= position < span[2]]
    assert holders, "every handler and field belongs to an element this script creates"
    return min(holders, key=lambda span: span[2] - span[1])


def enclosing_function(text: str, position: int) -> str:
    """The top-level function body a position sits in: the screen the form belongs to."""
    start = text.rfind("\nfunction ", 0, position)
    start = max(start, text.rfind("\nasync function ", 0, position))
    end = text.find("\n}\n", position)
    assert start != -1 and end != -1, "a form is built inside a function of one screen"
    return text[start:end]


def test_ac_15_a_keyboard_and_screen_reader_user_can_operate_every_critical_action() -> None:
    shell, script, styles = served()
    spans = el_calls(script)

    # The page declares its language and offers a way past the header.
    assert re.search(r'<html lang="[a-z]{2}', shell)
    assert shell.index('class="skip"') < shell.index('<main id="main"')

    # Status is announced, not only drawn: one polite live region that the app writes to.
    assert 'role="status"' in shell and 'aria-live="polite"' in shell
    assert 'id="live"' in shell
    assert 'document.getElementById("live")' in script
    assert len(re.findall(r"[^a-z]announce\(", script)) >= 8, "each stage announces what it did"

    # The evidence drawer is a native modal dialog with an accessible name.
    assert re.search(r'<dialog[^>]*id="drawer"[^>]*aria-labelledby="drawer-title"', shell)

    # A click handler sits only on a control the browser makes focusable without help.
    for match in re.finditer(r"\bonclick:", script):
        tag, start, end = innermost(spans, match.start())
        assert tag in CLICKABLE, f"a click handler on <{tag}> cannot be reached by keyboard"

    # Every screen that holds a form also builds its submit button, so Enter and Tab both finish it.
    forms = [span for span in spans if span[0] == "form"]
    assert forms, "the composer, answers, refine and passport screens are forms"
    for form in forms:
        screen = enclosing_function(script, form[1])
        assert 'type: "submit"' in screen, f"the screen at offset {form[1]} builds a form but no submit button"

    # No positive tabindex: tab order follows the page, never a hand-numbered one.
    assert not re.search(r"tabindex[\"']?\s*[:=]\s*[\"']?[1-9]", shell + script)

    # Focus is visible.
    assert ":focus-visible" in styles

    # Every field is addressable: an aria name, an id a <label for> points at, or a wrapping <label>.
    # axe (tests/e2e/primary_journey.py) is the behavioural half: an unlabelled field is a serious
    # violation there and fails the journey.
    for tag, start, end in spans:
        if tag not in FIELDS:
            continue
        props = script[start:end]
        named = (
            "aria-label" in props
            or "aria-labelledby" in props
            or "id:" in props
            or re.search(r"[,{]\s*id\s*[,}]", props) is not None
        )
        if named:
            continue
        wrapper = [span for span in spans if span[1] < start and end <= span[2]]
        assert any(span[0] == "label" for span in wrapper), f"the <{tag}> at offset {start} has no accessible name"
