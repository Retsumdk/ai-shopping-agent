"""The primary journey, in a real browser: request → questions → market → options → choice → shop.

AC-15 is the acceptance this proves: the first half of the journey (request, questions, market) is
finished with the keyboard alone, focus moves off the body on Tab, controls are native elements, the
page does not scroll sideways at 390 px, nothing is announced only by colour, and axe finds no
serious or critical violation on the three screens a reader actually spends time on.

Run it against a live server (``run_e2e.sh`` starts one):

    python3 tests/e2e/primary_journey.py --base http://127.0.0.1:8124
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

AXE = Path(__file__).resolve().parent / "vendor" / "axe.min.js"
REQUEST = (
    "I need a black winter coat. I'm 5'3\", usually size S/M, want something warm but not bulky, "
    "preferably wool, below the knee, under $200, and delivered to Washington, DC within one week."
)


def axe(page: Page, screen: str) -> list[str]:
    page.add_script_tag(path=str(AXE))
    result = page.evaluate(
        """async () => await axe.run(document, {resultTypes: ['violations']})"""
    )
    bad = [
        f"{row['id']} ({row['impact']}): {row['help']} — {len(row['nodes'])} node(s)"
        for row in result["violations"]
        if row["impact"] in {"serious", "critical"}
    ]
    print(f"axe {screen}: {len(result['violations'])} violation(s), {len(bad)} serious/critical")
    return bad


def tab_to(page: Page, tag: str, limit: int = 12) -> bool:
    """Tab until the focused element has this tag; the keyboard path a reader actually takes."""
    for _ in range(limit):
        page.keyboard.press("Tab")
        if page.evaluate("() => document.activeElement && document.activeElement.tagName") == tag:
            return True
    return False


def keyboard_run(page: Page, base: str) -> None:
    """No mouse: Tab to the request box, type, Tab to Research, then answer and continue by keys."""
    page.goto(base + "/", wait_until="networkidle")
    page.keyboard.press("Tab")
    assert page.evaluate("() => document.activeElement !== document.body"), "focus moves on Tab"
    assert tab_to(page, "TEXTAREA"), "the request box is reachable by Tab"
    page.keyboard.type(REQUEST[:60])
    assert tab_to(page, "BUTTON"), "a button follows the request box"
    page.keyboard.press("Enter")
    page.get_by_role("heading", name="A few things the request did not say").wait_for()
    assert tab_to(page, "SELECT"), "the question is a native select"
    page.keyboard.press("End")
    assert tab_to(page, "BUTTON"), "the continue button follows the select"
    page.keyboard.press("Enter")
    page.get_by_role("heading", name="The market, before any recommendation").wait_for()
    print("keyboard: request → questions → market finished without a mouse")


def journey(page: Page, base: str) -> None:
    page.goto(base + "/", wait_until="networkidle")
    page.get_by_label("Your request").fill(REQUEST)
    page.get_by_role("button", name="Research this").click()

    page.get_by_role("heading", name="A few things the request did not say").wait_for()
    assert page.locator("form select, form input[type=text]").count() >= 1
    selects = page.locator("form select")
    for index in range(selects.count()):
        selects.nth(index).select_option("__decide")
    page.get_by_role("button", name="Continue to the shops").click()

    page.get_by_role("heading", name="The market, before any recommendation").wait_for()
    page.get_by_role("button", name="See the options").click()

    page.get_by_role("heading", name="Options that survived your rules").wait_for()
    assert page.locator("article.card").count() >= 1, "the fixture shops return options"
    assert "meet every rule" in page.locator("p.lede").first.inner_text()

    page.locator("article.card button", has_text="Why this one?").first.click()
    page.get_by_role("dialog").wait_for()
    page.locator("#drawer-body li").first.wait_for()
    assert page.locator("#drawer-body li").count() >= 1
    page.get_by_role("button", name="Close").click()

    page.get_by_role("button", name="Better quality").click()
    note = page.locator(".order-tools p.note")
    note.first.wait_for()
    assert "reviews" in note.first.inner_text().lower(), "the re-order says what it sorted by"
    assert page.locator("article.card").count() >= 1

    page.get_by_role("button", name="Choose for me").click()
    page.get_by_role("heading", name="One choice, and what it costs you").wait_for()
    assert page.locator("article.card.pick li").count() >= 3, "a choice names its reasons"

    page.get_by_role("button", name="Take me to the shop").click()
    page.get_by_role("heading", name="Before you go to the shop").wait_for()
    assert "the retailer's page and terms are the record" in page.locator("main").inner_text().lower()
    link = page.get_by_role("link", name="Open the listing at the shop")
    assert link.get_attribute("href", timeout=1000) or link.get_attribute("href") is not None

    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement !== document.body"), "keyboard focus moves"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8124")
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()

    failures: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        console: list[str] = []
        page.on("pageerror", lambda error: console.append(f"pageerror: {error}"))
        page.on(
            "console",
            lambda message: console.append(f"console.{message.type}: {message.text}")
            if message.type == "error"
            else None,
        )

        page.goto(args.base + "/", wait_until="networkidle")
        failures += axe(page, "request")
        journey(page, args.base)
        failures += axe(page, "choice")

        keys = browser.new_page(viewport={"width": 1280, "height": 900})
        keyboard_run(keys, args.base)
        failures += axe(keys, "market")
        keys.close()

        phone = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        phone.on("pageerror", lambda error: console.append(f"phone pageerror: {error}"))
        journey(phone, args.base)
        overflow = phone.evaluate(
            "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        if overflow > 2:
            failures.append(f"phone: the page scrolls sideways by {overflow}px")
        print(f"phone 390x844: journey complete, sideways overflow {overflow}px")
        browser.close()

    if console:
        failures += console
    if failures:
        print("RESULT: FAIL")
        for line in failures:
            print(" -", line)
        return 1
    print("RESULT: PASS — primary journey complete, axe 0 serious/critical, no console errors")
    return 0


if __name__ == "__main__":
    sys.exit(main())
