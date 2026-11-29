"""Live conditions section (RDJ-4): stamp and next-open wording, the fragment
view and its states, and the home page's isolation from clock and weather.

All instants and zones are explicit, so these pass under any process time
zone (CI runs them under TZ=UTC and TZ=America/New_York as well).
"""

import logging
import re
import socket
from datetime import datetime, timedelta

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.urls import reverse

from pages.conditions import ConditionsEntry
from pages.content import fill, get_content
from pages.schedule import NextOpen
from pages.sections import live

LIVE = get_content()["live"]
NOW = "2026-11-17T17:40:00-07:00"
INSTANT = datetime.fromisoformat(NOW)

NEXT = {
    "CO": NextOpen("northridge-park", "Northridge Park", "2026-11-17T18:00:00-07:00"),
    "CA": NextOpen("ocean-park", "Ocean Park", "2026-11-17T17:00:00-08:00"),
    "NJ": NextOpen("pier-a-park", "Pier A Park", "2026-11-17T20:30:00-05:00"),
}
CITY = {
    "CO": ("Highlands Ranch", "America/Denver"),
    "CA": ("Santa Monica", "America/Los_Angeles"),
    "NJ": ("Hoboken", "America/New_York"),
}


def entry(state, available=True, next_open="default", stats=(41, 14, 10), verdict="breezy",
          updated_at=NOW, checked_at=NOW):  # fmt: skip
    city, tz = CITY[state]
    if next_open == "default":
        next_open = NEXT[state]
    if not available:
        stats, verdict, updated_at = (None, None, None), None, None
    return ConditionsEntry(
        city=city, state=state, available=available, next_open=next_open,
        temp_f=stats[0], wind_mph=stats[1], rain_pct=stats[2], verdict=verdict,
        updated_at=updated_at, time_zone=tz, checked_at=checked_at,
    )  # fmt: skip


def ago(minutes=0, seconds=0):
    return (INSTANT - timedelta(minutes=minutes, seconds=seconds)).isoformat()


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture
def conditions(monkeypatch):
    """Patch the fragment's get_conditions to return the given entries."""
    calls = []

    def use(entries):
        def fake(instant):
            calls.append(instant)
            return entries

        monkeypatch.setattr(live, "get_conditions", fake)
        return calls

    return use


def fragment_html(client):
    response = client.get(reverse("live-fragment"))
    assert response.status_code == 200
    return response.content.decode()


def cards(html):
    return re.findall(r"<article .*?</article>", html, re.S)


def stamp(html):
    return re.search(r"<span [^>]*data-live-stamp>(.*?)</span>", html, re.S).group(1)


def text(html):
    return html.replace("&#x27;", "'")


# stamp_text


@pytest.mark.parametrize("zone", ["UTC", "America/New_York"])
def test_stamp_just_now_and_minutes(process_tz, zone):
    process_tz(zone)
    assert live.stamp_text([entry("CO", updated_at=ago())], INSTANT) == LIVE["stampJustNow"]
    assert (
        live.stamp_text([entry("CO", updated_at=ago(5))], INSTANT)
        == "National Weather Service · updated 5 min ago"
    )


@pytest.mark.parametrize(
    ("age", "expected"),
    [
        (timedelta(seconds=59), LIVE["stampJustNow"]),
        (timedelta(seconds=60), fill(LIVE["stamp"], {"minutes": 1})),
        (timedelta(minutes=4, seconds=59), fill(LIVE["stamp"], {"minutes": 4})),
        (timedelta(minutes=5), fill(LIVE["stamp"], {"minutes": 5})),
    ],
)
def test_stamp_floors_to_whole_minutes(age, expected):
    updated = (INSTANT - age).isoformat()
    assert live.stamp_text([entry("CO", updated_at=updated)], INSTANT) == expected


def test_stamp_uses_the_oldest_available_update_across_offsets():
    # Ages 2, 7 and 3 minutes, each written in its city's own offset; the
    # failed city's checked_at is ignored while any city is available.
    entries = [
        entry("CO", updated_at=ago(2)),
        entry("CA", updated_at="2026-11-17T16:33:00-08:00"),
        entry("NJ", updated_at="2026-11-17T19:37:00-05:00"),
        entry("NJ", available=False, checked_at=ago(30)),
    ]
    assert live.stamp_text(entries, INSTANT) == fill(LIVE["stamp"], {"minutes": 7})


def test_stamp_clamps_a_future_update_to_just_now():
    future = (INSTANT + timedelta(minutes=3)).isoformat()
    assert live.stamp_text([entry("CO", updated_at=future)], INSTANT) == LIVE["stampJustNow"]


def test_stamp_down_uses_the_newest_check_when_all_unavailable():
    entries = [
        entry("CO", available=False, checked_at=ago(9)),
        entry("CA", available=False, checked_at="2026-11-17T16:35:00-08:00"),  # 5 min
        entry("NJ", available=False, checked_at=ago(12)),
    ]
    assert (
        live.stamp_text(entries, INSTANT)
        == "National Weather Service · last checked 5 min ago"
    )


def test_stamp_down_has_no_just_now_form():
    entries = [entry(s, available=False) for s in CITY]
    assert live.stamp_text(entries, INSTANT) == fill(LIVE["stampDown"], {"minutes": 0})
    assert live.down_stamp_text(INSTANT, INSTANT) == fill(LIVE["stampDown"], {"minutes": 0})


# next_open_text


@pytest.mark.parametrize("zone", ["UTC", "America/New_York"])
def test_next_open_wordings(process_tz, zone):
    process_tz(zone)
    tz = "America/Denver"
    assert live.next_open_text(None, tz, INSTANT) == LIVE["noOpenSlot"]
    assert live.next_open_text(NEXT["CO"], tz, INSTANT) == "Next open: Northridge Park, 6:00 pm"
    tomorrow = NextOpen("northridge-park", "Northridge Park", "2026-11-18T07:30:00-07:00")
    assert (
        live.next_open_text(tomorrow, tz, INSTANT)
        == "Next open: Northridge Park, tomorrow 7:30 am"
    )
    saturday = NextOpen("northridge-park", "Northridge Park", "2026-11-21T09:00:00-07:00")
    assert (
        live.next_open_text(saturday, tz, INSTANT)
        == "Next open: Northridge Park, Saturday 9:00 am"
    )


def test_next_open_compares_calendar_dates_not_24_hours():
    # 23:30 tonight to 07:30 tomorrow is 8 hours but a different date.
    late = datetime.fromisoformat("2026-11-17T23:30:00-07:00")
    slot = NextOpen("northridge-park", "Northridge Park", "2026-11-18T07:30:00-07:00")
    assert live.next_open_text(slot, "America/Denver", late) == (
        "Next open: Northridge Park, tomorrow 7:30 am"
    )
    # 07:00 to 07:30 two days later is 48.5 hours: a weekday, not tomorrow.
    early = datetime.fromisoformat("2026-11-17T07:00:00-07:00")
    later = NextOpen("northridge-park", "Northridge Park", "2026-11-19T07:30:00-07:00")
    assert live.next_open_text(later, "America/Denver", early) == (
        "Next open: Northridge Park, Thursday 7:30 am"
    )


@pytest.mark.parametrize("zone", ["UTC", "America/New_York"])
def test_next_open_same_instant_differs_by_zone(process_tz, zone):
    process_tz(zone)
    instant = datetime.fromisoformat("2026-11-17T20:30:00-08:00")  # 23:30 in New York
    slot = NextOpen("x", "Pier A Park", "2026-11-18T01:00:00-05:00")  # 22:00 in LA
    assert live.next_open_text(slot, "America/New_York", instant) == (
        "Next open: Pier A Park, tomorrow 1:00 am"
    )
    assert live.next_open_text(slot, "America/Los_Angeles", instant) == (
        "Next open: Pier A Park, 10:00 pm"
    )


# The fragment view


def test_fragment_renders_available_cards_in_order(client, conditions, no_network):
    calls = conditions([
        entry("CO", stats=(41, 14, 10), verdict="breezy"),
        entry("CA", stats=(66, 8, 0), verdict="playable"),
        entry("NJ", stats=(47, 9, 70), verdict="not_today"),
    ])  # fmt: skip
    html = fragment_html(client)
    assert calls == [INSTANT]
    co, ca, nj = cards(html)
    assert '<h3 class="live-card__city">Highlands Ranch, CO</h3>' in co
    assert "5:40 pm local time" in co
    assert '<span class="badge badge--breezy">Breezy</span>' in co
    for label, value in (("Temp", "41°"), ("Wind", "14 mph"), ("Rain", "10%")):
        assert re.search(rf"<dt[^>]*>{label}</dt><dd[^>]*>{value}</dd>", co)
    assert '<p class="live-card__next">Next open: Northridge Park, 6:00 pm</p>' in co
    assert "Santa Monica, CA" in ca and "4:40 pm local time" in ca
    assert '<span class="badge badge--playable">Playable</span>' in ca
    assert re.search(r"<dt[^>]*>Rain</dt><dd[^>]*>0%</dd>", ca)  # zero is shown
    assert "Next open: Ocean Park, 5:00 pm" in ca
    assert "Hoboken, NJ" in nj and "7:40 pm local time" in nj
    assert '<span class="badge badge--not_today">Not today</span>' in nj
    assert "Next open: Pier A Park, 8:30 pm" in nj
    assert stamp(html) == LIVE["stampJustNow"]
    assert "live__stamp--fresh" in html


def test_fragment_shows_zero_temperature_and_wind(client, conditions, no_network):
    conditions([entry("CO", stats=(0, 0, 0), verdict="not_today")])
    co = cards(fragment_html(client))[0]
    for label, value in (("Temp", "0°"), ("Wind", "0 mph"), ("Rain", "0%")):
        assert re.search(rf"<dt[^>]*>{label}</dt><dd[^>]*>{value}</dd>", co)


def test_fragment_unavailable_card_has_no_stats_or_badge(client, conditions, no_network):
    conditions([entry("CO"), entry("CA", verdict="playable"), entry("NJ", available=False)])
    html = fragment_html(client)
    nj = cards(html)[2]
    assert "Hoboken, NJ" in nj and "7:40 pm local time" in nj
    assert "<strong>Conditions unavailable for Hoboken right now.</strong>" in nj
    assert "Courts are still bookable." in nj
    for absent in ("<dl", "badge", "live-card__next", "Next open"):
        assert absent not in nj
    assert "live-notice" not in html
    assert stamp(html) == LIVE["stampJustNow"]


def test_fragment_no_slot_card_comes_before_availability(client, conditions, no_network):
    conditions([
        entry("CO", available=False, next_open=None),
        entry("CA", next_open=None, stats=(66, 8, 0), verdict="playable"),
        entry("NJ", stats=(47, 9, 70), verdict="not_today"),
    ])  # fmt: skip
    html = fragment_html(client)
    co, ca, nj = cards(html)
    for card in (co, ca):
        assert LIVE["noOpenSlot"] in card
        assert "local time" in card
        for absent in ("<dl", "badge", "Conditions unavailable", "Next open"):
            assert absent not in card
    assert "Not today" in nj
    assert stamp(html) == LIVE["stampJustNow"]


def test_fragment_mixed_no_slot_and_failed_cities_render_cards(client, conditions, no_network):
    conditions([
        entry("CO", available=False, next_open=None),
        entry("CA", available=False, checked_at=ago(0)),
        entry("NJ", verdict="breezy"),
    ])  # fmt: skip
    html = fragment_html(client)
    co, ca, nj = cards(html)
    assert LIVE["noOpenSlot"] in co
    assert "Conditions unavailable for Santa Monica right now." in ca
    assert "Breezy" in nj
    assert "live-notice" not in html


def test_fragment_all_no_slot_renders_three_cards(client, conditions, no_network):
    conditions([entry(state, available=False, next_open=None) for state in CITY])
    html = fragment_html(client)
    assert len(cards(html)) == 3
    assert html.count(LIVE["noOpenSlot"]) == 3
    assert "live-notice" not in html
    # The freshness rule is independent of the layout: nothing is available.
    assert stamp(html) == fill(LIVE["stampDown"], {"minutes": 0})
    assert "live__stamp--fresh" not in html


def test_fragment_all_unavailable_shows_one_notice(client, conditions, no_network):
    conditions([
        entry("CO", available=False, checked_at=ago(5)),
        entry("CA", available=False, next_open=None, checked_at=ago(5)),
        entry("NJ", available=False, checked_at=ago(5)),
    ])  # fmt: skip
    html = text(fragment_html(client))
    assert cards(html) == []
    assert html.count('class="live-notice"') == 1
    assert f"<strong>{LIVE['allUnavailableTitle']}</strong>" in html
    assert LIVE["allUnavailableBody"] in html
    assert re.search(
        r'<img class="live-notice__icon" src="/static/pages/live/conditions-unavailable.svg"'
        r' alt="" width="28" height="28">',
        html,
    )
    assert stamp(html) == "National Weather Service · last checked 5 min ago"
    assert "live__stamp--fresh" not in html


def test_fragment_exception_renders_notice_and_logs_once(client, monkeypatch, caplog,
                                                         no_network):  # fmt: skip
    def boom(instant):
        raise RuntimeError("weather layer exploded")

    monkeypatch.setattr(live, "get_conditions", boom)
    with caplog.at_level(logging.ERROR, logger="pages.sections.live"):
        response = client.get(reverse("live-fragment"), {"secret": "token-123"})
    assert response.status_code == 200
    html = text(response.content.decode())
    assert f"<strong>{LIVE['allUnavailableTitle']}</strong>" in html
    assert cards(html) == []
    assert stamp(html) == "National Weather Service · last checked 0 min ago"
    records = [r for r in caplog.records if r.name == "pages.sections.live"]
    assert len(records) == 1
    assert records[0].exc_info and records[0].exc_info[0] is RuntimeError
    assert "token-123" not in records[0].getMessage()
    assert "/live/" not in records[0].getMessage()
    cache_control = response.headers["Cache-Control"]
    for directive in ("no-cache", "no-store", "max-age=0"):
        assert directive in cache_control


def test_fragment_does_not_swallow_clock_errors(client, settings, conditions):
    calls = conditions([])
    settings.RALLY_NOW = "2026-11-17T17:40:00"  # no offset
    with pytest.raises(ImproperlyConfigured, match="RALLY_NOW"):
        client.get(reverse("live-fragment"))
    assert calls == []


def test_fragment_is_never_cached(client, conditions, no_network):
    conditions([entry("CO")])
    response = client.get(reverse("live-fragment"))
    cache_control = response.headers["Cache-Control"]
    for directive in ("no-cache", "no-store", "max-age=0"):
        assert directive in cache_control


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete", "head"])
def test_fragment_is_get_only(client, conditions, method):
    calls = conditions([entry("CO")])
    response = getattr(client, method)(reverse("live-fragment"))
    assert response.status_code == 405
    assert calls == []


def test_fragment_route_is_slash_live():
    assert reverse("live-fragment") == "/live/"


# Through the real conditions service and the local weather stub


def test_fragment_comp_04_values_from_the_stub(client, weather_stub):
    stub = weather_stub("ok")
    html = text(fragment_html(client))
    co, ca, nj = cards(html)
    expected = [
        (co, "Highlands Ranch, CO", "5:40 pm", "Breezy", ("41°", "14 mph", "10%"),
         "Northridge Park, 6:00 pm"),
        (ca, "Santa Monica, CA", "4:40 pm", "Playable", ("66°", "8 mph", "0%"),
         "Ocean Park, 5:00 pm"),
        (nj, "Hoboken, NJ", "7:40 pm", "Not today", ("47°", "9 mph", "70%"),
         "Pier A Park, 8:30 pm"),
    ]  # fmt: skip
    for card, city, local, badge, values, next_open in expected:
        assert city in card and f"{local} local time" in card and f">{badge}</span>" in card
        assert [m for m in re.findall(r"<dd[^>]*>(.*?)</dd>", card)] == list(values)
        assert f"Next open: {next_open}" in card
    assert stamp(html) == "National Weather Service · updated just now"
    assert stub.hits["points"] == {"CO": 1, "CA": 1, "NJ": 1}


def test_fragment_fail_one_from_the_stub(client, weather_stub):
    weather_stub("weather-fail-one")
    co, ca, nj = cards(text(fragment_html(client)))
    assert "Breezy" in co and "Playable" in ca
    assert "Conditions unavailable for Hoboken right now." in nj
    assert "Courts are still bookable." in nj


def test_fragment_fail_all_from_the_stub(client, weather_stub):
    weather_stub("weather-fail-all")
    html = text(fragment_html(client))
    assert cards(html) == []
    assert "Live conditions are unavailable right now." in html
    assert stamp(html) == "National Weather Service · last checked 0 min ago"


# The section in "/"


def test_home_never_reads_clock_weather_or_database(client, monkeypatch, no_network):
    def refuse(*args, **kwargs):
        raise AssertionError("/ must not read the clock or the weather")

    monkeypatch.setattr(live, "now", refuse)
    monkeypatch.setattr(live, "get_conditions", refuse)
    # No django_db mark: any database query would raise here.
    response = client.get(reverse("home"))
    assert response.status_code == 200
    assert "no-store" in response.headers["Cache-Control"]


def test_home_renders_the_loading_section(client, no_network):
    page = client.get(reverse("home")).content.decode()
    section = re.search(r'<section id="live".*?</section>', page, re.S).group(0)
    assert 'aria-labelledby="live-heading"' in section
    assert f'<h2 id="live-heading">{LIVE["heading"]}</h2>' in section
    assert LIVE["eyebrow"] in section
    status = re.search(r'<p [^>]*role="status"[^>]*>(.*?)</p>', section, re.S).group(1)
    assert LIVE["stampLoading"] in status
    results = re.search(
        r'<div class="live__results" aria-live="polite" aria-busy="true" data-live-results>'
        r"(.*?)<template",
        section,
        re.S,
    ).group(1)
    assert LIVE["stampLoading"] not in results  # the status sits outside the busy region
    assert results.count('class="live__box live-skeleton" aria-hidden="true"') == 3
    assert 'class="live__grid live__skeleton" aria-busy="true"' in results
    fallback = re.search(r"<template data-live-fallback>(.*?)</template>", section, re.S)
    assert LIVE["allUnavailableTitle"] in fallback.group(1)
    assert "<img" not in fallback.group(1)
    assert 'href="/static/pages/live/live.css"' in page.split('<section id="live"')[0]
    after = page.split('<section id="live"', 1)[1].split("</section>", 1)[1]
    assert after.lstrip().startswith('<script src="/static/pages/live/live.js" defer></script>')


def test_section_context_is_static():
    context = live.section_context(None)
    assert set(context) == {"stamp_sample"}
    assert context["stamp_sample"] == fill(LIVE["stampDown"], {"minutes": 10})
