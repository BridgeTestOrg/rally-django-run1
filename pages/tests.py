import json
import re
import socket
import time as time_module
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import SystemCheckError
from django.template import engines
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from pages import checks, clock, content, formatting, views

COMP_NOW = "2026-11-17T17:40:00-07:00"
SECTION_IDS = ("live", "courts", "how", "waitlist", "faq")


@pytest.fixture
def no_network(monkeypatch):
    """Fail any attempt to open a network connection."""

    def refuse(*args, **kwargs):
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture
def process_tz(monkeypatch):
    """Set the process time zone; restore it afterwards."""

    def set_tz(name):
        monkeypatch.setenv("TZ", name)
        time_module.tzset()

    yield set_tz
    monkeypatch.undo()
    time_module.tzset()


def render(source, **context):
    return engines["django"].from_string(source).render(context)


# The clock


def test_now_unset_returns_current_time(settings):
    settings.RALLY_NOW = None
    result = clock.now()
    assert result.utcoffset() is not None
    assert abs(result - timezone.now()) < timedelta(seconds=1)


def test_now_at_comp_time(settings):
    settings.RALLY_NOW = COMP_NOW
    result = clock.now()
    assert result == datetime(2026, 11, 18, 0, 40, tzinfo=UTC)
    assert result.utcoffset() == timedelta(hours=-7)


def test_now_accepts_z_suffix(settings):
    settings.RALLY_NOW = "2026-11-18T00:40:00Z"
    assert clock.now() == datetime(2026, 11, 18, 0, 40, tzinfo=UTC)


def test_now_honors_a_changed_setting(settings):
    settings.RALLY_NOW = COMP_NOW
    assert clock.now() == datetime(2026, 11, 18, 0, 40, tzinfo=UTC)
    settings.RALLY_NOW = "2026-11-21T09:00:00-05:00"
    second = clock.now()
    assert second == datetime(2026, 11, 21, 14, 0, tzinfo=UTC)
    assert second.utcoffset() == timedelta(hours=-5)


@pytest.mark.parametrize(
    "value",
    [
        "2026-11-17T17:40",  # no offset
        "2026-11-17T17:40:00",  # no offset
        "2026-11-17",  # date only
        "not a time",
        "2026-13-40T17:40:00-07:00",  # explicit offset but does not parse
        "2026-11-17T17:40:00-0700",  # offset without the colon
    ],
)
def test_now_rejects_invalid_values(settings, value):
    settings.RALLY_NOW = value
    with pytest.raises(ImproperlyConfigured, match="RALLY_NOW"):
        clock.now()


def test_now_preserves_parse_error_as_cause(settings):
    settings.RALLY_NOW = "2026-13-40T17:40:00-07:00"
    with pytest.raises(ImproperlyConfigured) as excinfo:
        clock.now()
    assert isinstance(excinfo.value.__cause__, ValueError)


def test_system_check_reports_invalid_rally_now(settings):
    settings.RALLY_NOW = "2026-11-17T17:40"
    errors = checks.check_rally_now()
    assert [error.id for error in errors] == ["pages.E001"]
    assert "RALLY_NOW" in errors[0].msg
    with pytest.raises(SystemCheckError, match="pages.E001"):
        call_command("check")


def test_system_check_passes_valid_or_unset(settings):
    settings.RALLY_NOW = COMP_NOW
    assert checks.check_rally_now() == []
    settings.RALLY_NOW = None
    assert checks.check_rally_now() == []
    call_command("check")


# Formatting

DENVER = "America/Denver"


def at(text):
    return datetime.fromisoformat(text)


@pytest.mark.parametrize(
    ("helper", "instant", "tz", "expected"),
    [
        (formatting.time, "2026-11-18T01:00:00Z", DENVER, "6:00 pm"),
        (formatting.time, "2026-11-18T07:00:00Z", DENVER, "12:00 am"),
        (formatting.time, "2026-11-18T19:00:00Z", DENVER, "12:00 pm"),
        (formatting.time, "2026-11-18T15:05:00Z", DENVER, "8:05 am"),
        (formatting.hour, "2026-11-18T05:00:00Z", DENVER, "10 pm"),
        (formatting.hour, "2026-11-18T07:00:00Z", DENVER, "12 am"),
        (formatting.hour, "2026-11-18T19:00:00Z", DENVER, "12 pm"),
        (formatting.date, "2026-11-02T18:00:00Z", DENVER, "2 Nov"),
        # 00:30 UTC on 3 Nov is still 2 Nov in Denver.
        (formatting.date, "2026-11-03T00:30:00Z", DENVER, "2 Nov"),
        (formatting.date, "2026-11-03T00:30:00Z", "UTC", "3 Nov"),
        (formatting.weekday, "2026-11-21T18:00:00Z", DENVER, "Saturday"),
        # 01:00 UTC on Sunday 22 Nov is still Saturday in Los Angeles.
        (formatting.weekday, "2026-11-22T01:00:00Z", "America/Los_Angeles", "Saturday"),
    ],
)
def test_formatting(helper, instant, tz, expected):
    result = helper(at(instant), tz)
    assert result == expected
    assert result.isascii()


@pytest.mark.parametrize("process_zone", ["UTC", "America/New_York", "Asia/Tokyo"])
def test_formatting_ignores_process_time_zone(process_tz, process_zone):
    process_tz(process_zone)
    instant = at("2026-11-18T01:00:00Z")
    assert formatting.time(instant, DENVER) == "6:00 pm"
    assert formatting.hour(instant, DENVER) == "6 pm"
    assert formatting.date(instant, DENVER) == "17 Nov"
    assert formatting.weekday(instant, DENVER) == "Tuesday"


@pytest.mark.parametrize(
    "helper", [formatting.time, formatting.hour, formatting.date, formatting.weekday]
)
def test_formatting_rejects_naive_datetimes(helper):
    with pytest.raises(ValueError):
        helper(datetime(2026, 11, 18, 1, 0), DENVER)


# Content


def test_get_content_loads_once(monkeypatch):
    calls = []
    real_load = content._load

    def counting_load(path):
        calls.append(path)
        return real_load(path)

    monkeypatch.setattr(content, "_content", None)
    monkeypatch.setattr(content, "_load", counting_load)
    first = content.get_content()
    second = content.get_content()
    assert first is second
    assert len(calls) == 1
    assert calls[0] == Path(settings.BASE_DIR) / "content" / "rally.json"
    assert first["site"]["name"] == "rally"


def write_json(tmp_path, data):
    path = tmp_path / "rally.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def valid_content():
    path = Path(settings.BASE_DIR) / "content" / "rally.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_load_accepts_the_shipped_content(tmp_path):
    assert content._load(write_json(tmp_path, valid_content()))["hero"]


def test_load_reports_missing_file(tmp_path):
    missing = tmp_path / "absent.json"
    with pytest.raises(ImproperlyConfigured, match="absent.json"):
        content._load(missing)


def test_load_reports_invalid_json(tmp_path):
    path = tmp_path / "rally.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ImproperlyConfigured, match="not valid JSON"):
        content._load(path)


def test_load_reports_missing_required_key(tmp_path):
    data = valid_content()
    del data["hero"]["courtArtLabel"]
    with pytest.raises(ImproperlyConfigured, match="hero.courtArtLabel"):
        content._load(write_json(tmp_path, data))


def test_load_reports_bad_card_mapping(tmp_path):
    data = valid_content()
    data["hero"]["card"]["byTimeZone"]["America/Denver"] = {"name": "Highlands Ranch, CO"}
    with pytest.raises(ImproperlyConfigured, match="America/Denver"):
        content._load(write_json(tmp_path, data))


def test_load_reports_unknown_header_fragment(tmp_path):
    data = valid_content()
    data["header"]["nav"][0]["href"] = "#nowhere"
    with pytest.raises(ImproperlyConfigured, match="#nowhere"):
        content._load(write_json(tmp_path, data))


def test_fill_known_and_unknown_placeholders():
    assert content.fill("{count} courts open {day}", {"count": 4, "day": "today"}) == (
        "4 courts open today"
    )
    assert content.fill("updated {minutes} min ago {other}", {"minutes": 5}) == (
        "updated 5 min ago {other}"
    )


def test_fill_does_not_recurse_into_replacements():
    assert content.fill("{a} and {b}", {"a": "{b}", "b": "B"}) == "{b} and B"


def test_fill_tag_escapes_output():
    html = render(
        '{% load rally %}{% fill text email=email %}',
        text="{email} joined",
        email="<b>sam</b>@example.com",
    )
    assert html == "&lt;b&gt;sam&lt;/b&gt;@example.com joined"


# The page


def test_home_page_renders(client, no_network):
    response = client.get(reverse("home"))
    assert response.status_code == 200
    page = response.content.decode()
    data = content.get_content()
    assert f"<title>{data['site']['title']}</title>" in page
    assert f'<meta name="description" content="{data["site"]["description"]}">' in page
    assert "<h1>Rally</h1>" not in page
    for section_id in SECTION_IDS:
        assert page.count(f'id="{section_id}"') == 1
    assert page.count("<h1") == 1
    # Court-row names (RDJ-5 finder results) are h3s whose number depends on the clock.
    assert len(re.findall(r"<h[23][ >](?!class=\"court-row__name\")", page)) == 8
    assert page.count("<details") == 5
    default = data["hero"]["card"]["default"]
    for text in (default["badge"], default["name"], default["line"]):
        assert text in page
    assert 'id="hero-card-data"' in page
    assert "pages/hero.js" in page


@pytest.mark.parametrize("method", ["get", "head", "post"])
def test_home_allows_get_head_post_and_is_never_cached(client, no_network, method):
    response = getattr(client, method)(reverse("home"))
    assert response.status_code == 200
    assert "no-store" in response["Cache-Control"]


def test_home_post_renders_the_full_page(client, no_network):
    response = client.post(reverse("home"), {"email": "sam@example.com"})
    assert response.status_code == 200
    for section_id in SECTION_IDS:
        assert f'id="{section_id}"' in response.content.decode()


@pytest.mark.parametrize("method", ["put", "patch", "delete", "options"])
def test_home_rejects_other_methods(client, method):
    response = getattr(client, method)(reverse("home"))
    assert response.status_code == 405


def test_header_and_hero_links_target_existing_ids(client, no_network):
    page = client.get(reverse("home")).content.decode()
    targets = set(re.findall(r'href="#([a-z-]+)"', page))
    assert targets >= {"courts", "how", "faq", "waitlist", "live"}
    for target in targets:
        assert f'id="{target}"' in page


@pytest.mark.parametrize(
    ("section_id", "key"), [("live", "live"), ("courts", "finder"), ("waitlist", "waitlist")]
)
def test_section_shells_are_heading_only(client, no_network, section_id, key):
    page = client.get(reverse("home")).content.decode()
    match = re.search(rf'<section id="{section_id}".*?</section>', page, re.S)
    assert match
    shell = match.group(0)
    data = content.get_content()[key]
    assert data["eyebrow"] in shell
    assert re.search(rf'<h2 id="{section_id}-heading">{re.escape(data["heading"])}</h2>', shell)
    assert f'aria-labelledby="{section_id}-heading"' in shell
    if section_id == "waitlist":
        # RDJ-6 filled this shell with the waitlist form; its anchor and
        # heading above still hold, and tests/unit/test_waitlist.py covers it.
        return
    if section_id == "courts":
        return  # RDJ-5 replaced the finder shell with the working section.
    for tag in ("<form", "<input", "<button", "<script", "<h3", "<ul", "<ol"):
        assert tag not in shell


def test_sections_receive_the_original_request(client, monkeypatch, no_network):
    seen = {}
    for name in ("live", "finder", "waitlist"):
        module = getattr(views, name)

        def section_context(request, name=name):
            seen[name] = request
            return {}

        monkeypatch.setattr(module, "section_context", section_context)
    response = client.get(reverse("home"), {"day": "sat"})
    assert response.status_code == 200
    assert set(seen) == {"live", "finder", "waitlist"}
    requests = list(seen.values())
    assert all(request is requests[0] for request in requests)
    assert requests[0].GET["day"] == "sat"


# Shared partials


@pytest.mark.parametrize(
    "variant", ["playable", "breezy", "not_today", "open", "closed", "success", "duplicate"]
)
def test_badge_variants(variant):
    html = render(
        '{% include "pages/components.html#badge" with label=label variant=variant %}',
        label="Label <x>",
        variant=variant,
    )
    assert f'<span class="badge badge--{variant}">Label &lt;x&gt;</span>' in html


@pytest.mark.parametrize("variant", ["ball", "ghost", "court"])
def test_button_link_and_button_branches(variant):
    link = render(
        '{% include "pages/components.html#button" with label="Go" variant=variant href="#waitlist" %}',
        variant=variant,
    )
    assert f'<a class="button button--{variant}" href="#waitlist">' in link
    assert "<button" not in link
    button = render(
        '{% include "pages/components.html#button" with label="Go" variant=variant %}',
        variant=variant,
    )
    assert f'<button class="button button--{variant}" type="button">' in button
    submit = render(
        '{% include "pages/components.html#button" with label="Go" variant=variant type="submit" %}',
        variant=variant,
    )
    assert 'type="submit"' in submit


def test_loading_button_is_disabled_and_busy():
    html = render(
        '{% include "pages/components.html#button" with label="Joining" variant="court" type="submit" loading=True %}'
    )
    assert 'class="button button--court is-loading"' in html
    assert re.search(r"<button[^>]*\sdisabled[\s>]", html)
    assert 'aria-busy="true"' in html
    assert '<span class="spinner" aria-hidden="true"></span>' in html
    assert '<span class="button__label">Joining</span>' in html


def test_loading_link_drops_href_and_is_aria_disabled():
    html = render(
        '{% include "pages/components.html#button" with label="Go" variant="ball" href="#x" loading=True %}'
    )
    assert "href=" not in html
    assert 'aria-disabled="true"' in html
    assert 'aria-busy="true"' in html


def test_segmented_radio_group():
    html = render(
        '{% include "pages/components.html#segmented" with name="state" legend="State" options=options selected="CO" id_prefix="finder-state" %}',
        options=[("all", "All"), ("CO", "CO"), ("CA", "CA")],
    )
    assert "<fieldset" in html
    assert '<legend class="segmented__legend">State</legend>' in html
    radios = re.findall(r"<input[^>]*>", html)
    assert len(radios) == 3
    assert all('type="radio"' in radio and 'name="state"' in radio for radio in radios)
    ids = [re.search(r'id="([^"]+)"', radio).group(1) for radio in radios]
    assert ids == ["finder-state-0", "finder-state-1", "finder-state-2"]
    for radio_id in ids:
        assert f'for="{radio_id}"' in html
    checked = [radio for radio in radios if " checked" in radio]
    assert len(checked) == 1 and 'value="CO"' in checked[0]


def test_section_heading_partial():
    html = render_to_string(
        "pages/components.html#section_heading",
        {"eyebrow": "FAQ", "heading": "Questions", "tone": "dark", "id": "faq-heading"},
    )
    assert 'class="section-heading section-heading--dark"' in html
    assert '<h2 id="faq-heading">Questions</h2>' in html


# Static guards (AC-6)

APP_DIRS = ("pages", "rally")


def python_sources():
    base = Path(settings.BASE_DIR)
    for app in APP_DIRS:
        for path in (base / app).rglob("*.py"):
            if path.name == "tests.py" or "migrations" in path.parts:
                continue
            yield base, path


def test_only_the_clock_reads_the_time():
    pattern = re.compile(r"datetime\.now\(|timezone\.now\(|date\.today\(|time\.time\(")
    offenders = [
        str(path.relative_to(base))
        for base, path in python_sources()
        if path.relative_to(base).as_posix() != "pages/clock.py"
        and pattern.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_only_settings_read_os_environ():
    offenders = [
        str(path.relative_to(base))
        for base, path in python_sources()
        if path.relative_to(base).as_posix() != "rally/settings.py"
        and "os.environ" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []
