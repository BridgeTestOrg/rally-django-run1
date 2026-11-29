"""Waitlist browser tests (comps 13-17), run against ``live_server``.

These need pytest-playwright and an installed Chromium. The browser harness
(the dependency, shared console-error fixtures and CI browser steps) is not in
the repository yet, so the module skips itself when Playwright is missing.
Locally: ``uv run --with pytest-playwright pytest tests/browser/test_waitlist.py``
after ``playwright install chromium``.
"""

import os
import re
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api", reason="pytest-playwright is not installed")

from playwright.sync_api import expect  # noqa: E402

from pages.models import WaitlistSignup  # noqa: E402

# Playwright's sync API runs an event loop in the test thread; the ORM calls
# below are synchronous and safe there.
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")

COMP_NOW = "2026-11-17T17:40:00-07:00"
DESKTOP = {"width": 1280, "height": 800}
PHONE = {"width": 390, "height": 844}
SCREENS = Path(__file__).resolve().parents[2] / "test-results" / "screens"

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def comp_clock(settings):
    settings.RALLY_NOW = COMP_NOW


@pytest.fixture
def console(page):
    """Collect console errors and page errors; assert none at teardown."""
    errors = []
    page.on("console", lambda msg: msg.type in ("error", "warning") and errors.append(msg.text))
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    yield errors
    assert errors == []


@pytest.fixture
def home(page, live_server, console):
    def open_(viewport=DESKTOP):
        page.set_viewport_size(viewport)
        page.goto(live_server.url + "/#waitlist")
        return page

    return open_


def section_shot(page, name):
    SCREENS.mkdir(parents=True, exist_ok=True)
    page.locator("#waitlist").screenshot(path=str(SCREENS / f"{name}.png"))


def fill(page, email, city="highlands-ranch", level="mid"):
    page.fill("#waitlist-email", email)
    page.select_option("#waitlist-city", city)
    page.locator(f'#waitlist input[name="level"][value="{level}"]').check(force=True)


@pytest.mark.parametrize("viewport, tag", [(DESKTOP, "desktop"), (PHONE, "phone")])
def test_default_layout_and_measured_boxes(home, viewport, tag):
    page = home(viewport)
    section_shot(page, f"{tag}-13-waitlist")
    page.locator("#waitlist").scroll_into_view_if_needed()
    if tag == "desktop":
        section = page.locator("#waitlist").bounding_box()
        card = page.locator(".waitlist__card").bounding_box()
        lead = page.locator(".waitlist__intro").bounding_box()
        assert abs(card["x"] - 611) <= 4
        assert abs(card["width"] - 585) <= 4
        assert abs(card["y"] - section["y"] - 72) <= 4
        assert abs(lead["x"] - 84) <= 4
    page.goto(page.url.split("#")[0])
    section_shot(page, f"{tag}-01-waitlist-region")


def test_bad_email(home):
    page = home()
    fill(page, "sam@")
    page.click("#waitlist .waitlist-form__submit")
    error = page.locator("#waitlist-email-error")
    expect(error).to_have_text("Enter an email address like sam@example.com.")
    field = page.locator("#waitlist-email")
    expect(field).to_have_value("sam@")
    expect(field).to_have_attribute("aria-invalid", "true")
    described = field.get_attribute("aria-describedby")
    expect(page.locator(f"#{described}")).to_have_text(error.inner_text())
    section_shot(page, "desktop-14-waitlist-error")


def test_success_and_duplicate(home):
    page = home()
    fill(page, "sam@example.com", "highlands-ranch", "mid")
    page.click("#waitlist .waitlist-form__submit")
    expect(page.locator(".waitlist-result__title")).to_have_text("You're #1 for Highlands Ranch, CO.")
    cta = page.get_by_role("link", name="Browse courts")
    expect(cta).to_have_attribute("href", "#courts")
    section_shot(page, "desktop-17-waitlist-success")

    page.reload()
    fill(page, "sam@example.com", "hoboken", "pro")
    page.click("#waitlist .waitlist-form__submit")
    expect(page.locator(".waitlist-result__title")).to_have_text("You're already on the list.")
    body = page.locator(".waitlist-result__body")
    expect(body).to_contain_text("17 Nov")
    expect(body).to_contain_text("Highlands Ranch, CO")
    section_shot(page, "desktop-16-waitlist-already-on-list")


def test_joining_and_double_press(home):
    page = home()
    held = []
    page.route(re.compile(r".*/$"), lambda route: held.append(route) if route.request.method == "POST" else route.continue_())
    fill(page, "sam@example.com")
    button = page.locator("#waitlist .waitlist-form__submit")
    button.click()
    page.wait_for_function("document.querySelector('#waitlist .waitlist-form__submit').disabled")
    expect(button).to_be_disabled()
    expect(button).to_have_text("Joining…")
    expect(page.locator("#waitlist [role=status]")).to_contain_text("Joining…")
    section_shot(page, "desktop-15-waitlist-joining")
    button.click(force=True)
    page.evaluate("document.querySelector('[data-waitlist-form]').requestSubmit()")
    page.wait_for_timeout(300)
    assert len(held) == 1
    held[0].continue_()
    expect(page.locator(".waitlist-result__title")).to_have_text("You're #1 for Highlands Ranch, CO.")
    assert WaitlistSignup.objects.filter(email="sam@example.com").count() == 1


def test_reduced_motion_stops_the_spinner(home):
    page = home()
    page.emulate_media(reduced_motion="reduce")
    held = []
    page.route(re.compile(r".*/$"), lambda route: held.append(route) if route.request.method == "POST" else route.continue_())
    fill(page, "sam@example.com")
    page.click("#waitlist .waitlist-form__submit")
    spinner = page.locator("#waitlist .waitlist-form__submit .spinner")
    expect(spinner).to_be_attached()
    assert spinner.evaluate("e => getComputedStyle(e).animationName") == "none"
    held[0].continue_()
    expect(page.locator(".waitlist-result__title")).to_be_visible()


def test_no_js_native_post(browser, live_server):
    context = browser.new_context(java_script_enabled=False, viewport=DESKTOP)
    page = context.new_page()
    try:
        page.goto(live_server.url + "/")
        fill(page, "sam@")
        with page.expect_navigation():
            page.click("#waitlist .waitlist-form__submit")
        expect(page.locator("#waitlist-email-error")).to_be_visible()
        expect(page.locator("#waitlist-email")).to_have_value("sam@")

        fill(page, "sam@example.com")
        with page.expect_navigation() as nav:
            page.click("#waitlist .waitlist-form__submit")
        assert nav.value.status == 200
        expect(page.locator(".waitlist-result__title")).to_have_text("You're #1 for Highlands Ranch, CO.")
    finally:
        context.close()


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE, {"width": 320, "height": 800}])
def test_control_sizes_and_no_sideways_scroll(home, viewport):
    page = home(viewport)
    for selector in ("#waitlist-email", "#waitlist-city", "#waitlist .segmented__option", "#waitlist .waitlist-form__submit"):
        for box in [el.bounding_box() for el in page.locator(selector).all()]:
            assert box["height"] >= 44, selector
    assert page.locator("#waitlist .waitlist-form__submit").bounding_box()["height"] >= 48
    assert page.evaluate("document.documentElement.scrollWidth") <= viewport["width"]
    lines = page.locator("#waitlist .segmented__label").evaluate_all("els => els.map(e => e.getClientRects().length)")
    assert lines == [1, 1, 1]
