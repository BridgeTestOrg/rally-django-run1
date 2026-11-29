import json
import threading
import time
from datetime import datetime, timedelta

import pytest
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured

from pages import conditions, courts, weather
from pages.conditions import ConditionsEntry, get_conditions
from pages.schedule import NextOpen
from pages.weather import Forecast, Period

COMP_EXPECTED = [
    ConditionsEntry(
        city="Highlands Ranch", state="CO", available=True,
        next_open=NextOpen("northridge-park", "Northridge Park", "2026-11-17T18:00:00-07:00"),
        temp_f=41, wind_mph=14, rain_pct=10, verdict="breezy",
        updated_at="2026-11-17T17:40:00-07:00", time_zone="America/Denver",
        checked_at="2026-11-17T17:40:00-07:00",
    ),
    ConditionsEntry(
        city="Santa Monica", state="CA", available=True,
        next_open=NextOpen("ocean-park", "Ocean Park", "2026-11-17T17:00:00-08:00"),
        temp_f=66, wind_mph=8, rain_pct=0, verdict="playable",
        updated_at="2026-11-17T16:40:00-08:00", time_zone="America/Los_Angeles",
        checked_at="2026-11-17T16:40:00-08:00",
    ),
    ConditionsEntry(
        city="Hoboken", state="NJ", available=True,
        next_open=NextOpen("pier-a-park", "Pier A Park", "2026-11-17T20:30:00-05:00"),
        temp_f=47, wind_mph=9, rain_pct=70, verdict="not_today",
        updated_at="2026-11-17T19:40:00-05:00", time_zone="America/New_York",
        checked_at="2026-11-17T19:40:00-05:00",
    ),
]  # fmt: skip


def unavailable(entry):
    return (entry.temp_f, entry.wind_mph, entry.rain_pct, entry.verdict, entry.updated_at) == (
        None, None, None, None, None,
    )  # fmt: skip


def test_fresh_fetch_at_comp_time(weather_stub, comp_instant):
    stub = weather_stub("ok")
    assert get_conditions(comp_instant) == COMP_EXPECTED
    assert stub.hits["points"] == {"CO": 1, "CA": 1, "NJ": 1}
    assert set(stub.hits["user_agent"].values()) == {"Rally test app (hello@example.com)"}


def test_cache_hits_are_reused(weather_stub, comp_instant):
    stub = weather_stub("ok")
    get_conditions(comp_instant)
    later = comp_instant + timedelta(minutes=5)
    entries = get_conditions(later)
    assert stub.hits["points"] == {"CO": 1, "CA": 1, "NJ": 1}
    assert [e.updated_at for e in entries] == [e.updated_at for e in COMP_EXPECTED]
    assert entries[0].checked_at == "2026-11-17T17:45:00-07:00"


def test_misses_are_fetched_in_parallel(weather_stub, comp_instant):
    weather_stub("weather-slow")  # each hourly call waits 2 s
    started = time.monotonic()
    entries = get_conditions(comp_instant)
    assert time.monotonic() - started < 2.9  # one after another would be 6 s
    assert [e.available for e in entries] == [True, True, True]


def test_one_city_fails(weather_stub, comp_instant, caplog):
    stub = weather_stub("weather-fail-one")
    entries = get_conditions(comp_instant)
    assert entries[:2] == COMP_EXPECTED[:2]
    hoboken = entries[2]
    assert hoboken.available is False and unavailable(hoboken)
    assert hoboken.next_open == COMP_EXPECTED[2].next_open
    assert hoboken.checked_at == "2026-11-17T19:40:00-05:00"
    failures = [r for r in caplog.records if "Hoboken" in r.getMessage()]
    assert len(failures) == 1 and "points" in failures[0].getMessage()
    # Hoboken is retried; the cached cities are not.
    get_conditions(comp_instant)
    assert stub.hits["points"] == {"CO": 1, "CA": 1, "NJ": 2}


def test_every_city_fails(weather_stub, comp_instant):
    weather_stub("weather-fail-all")
    entries = get_conditions(comp_instant)
    assert [e.city for e in entries] == ["Highlands Ranch", "Santa Monica", "Hoboken"]
    assert all(not e.available and unavailable(e) and e.next_open for e in entries)


def test_timeout_marks_every_city_unavailable_and_caches_nothing(weather_stub, comp_instant):
    stub = weather_stub("weather-timeout")
    started = time.monotonic()
    entries = get_conditions(comp_instant)
    assert time.monotonic() - started < 3.5
    assert all(not e.available and e.next_open for e in entries)
    for city_key in ("highlands-ranch", "santa-monica", "hoboken"):
        assert cache.get(weather.cache_key(city_key)) is None
    assert stub.hits["points"] == {"CO": 1, "CA": 1, "NJ": 1}


def test_no_next_slot_means_no_fetch(monkeypatch, comp_instant):
    monkeypatch.setattr(conditions, "next_open_for_city", lambda group, instant: None)

    def refuse(*args, **kwargs):
        raise AssertionError("fetched without a next open slot")

    monkeypatch.setattr(weather, "fetch_forecast", refuse)
    monkeypatch.setattr(weather, "read_cached", refuse)
    entries = get_conditions(comp_instant)
    assert all(e.next_open is None and not e.available and unavailable(e) for e in entries)


def test_uncovered_slot_is_unavailable_but_stays_cached(monkeypatch, comp_instant, caplog):
    start = datetime.fromisoformat("2026-11-20T00:00:00+00:00")
    elsewhere = (Period(start, start + timedelta(hours=1), 50, 5, 5),)
    monkeypatch.setattr(weather, "fetch_forecast", lambda *args: elsewhere)
    entries = get_conditions(comp_instant)
    assert all(not e.available and e.next_open for e in entries)
    cached = cache.get(weather.cache_key("hoboken"))
    assert cached["periods"] == list(elsewhere)
    uncovered = [r for r in caplog.records if "does not cover" in r.getMessage()]
    assert len(uncovered) == 3


def test_submission_errors_are_per_city(monkeypatch, weather_stub, comp_instant):
    weather_stub("ok")
    real_submit = conditions.ThreadPoolExecutor.submit
    calls = []

    def flaky_submit(self, fn, *args, **kwargs):
        calls.append(args)
        if len(calls) == 2:
            raise RuntimeError("cannot start a thread")
        return real_submit(self, fn, *args, **kwargs)

    monkeypatch.setattr(conditions.ThreadPoolExecutor, "submit", flaky_submit)
    entries = get_conditions(comp_instant)
    assert [e.available for e in entries] == [True, False, True]


def test_late_worker_results_never_enter_the_cache(monkeypatch, weather_stub, comp_instant):
    stub = weather_stub("ok")
    release = threading.Event()
    finished = threading.Event()
    real_fetch = weather.fetch_forecast

    def controlled(lat, lon, weather_url, deadline):
        if lat > 40:  # Hoboken: hold the worker past the request's deadline
            release.wait(10)
            try:
                return real_fetch(lat, lon, weather_url, time.monotonic() + 3)
            finally:
                finished.set()
        return real_fetch(lat, lon, weather_url, deadline)

    monkeypatch.setattr(weather, "fetch_forecast", controlled)
    monkeypatch.setattr(weather, "FETCH_BUDGET_SECONDS", 0.5)
    try:
        entries = get_conditions(comp_instant)
        assert [e.available for e in entries] == [True, True, False]
    finally:
        release.set()
        assert finished.wait(10)
    assert stub.hits["hourly"]["NJ"] == 1  # the late fetch did complete
    assert cache.get(weather.cache_key("hoboken")) is None
    assert cache.get(weather.cache_key("santa-monica")) is not None


def test_cache_hits_are_resolved_before_any_network(monkeypatch, comp_instant):
    stamp = comp_instant - timedelta(minutes=1)
    periods = tuple(
        Period(comp_instant - timedelta(hours=2), comp_instant + timedelta(hours=8), 60, 5, 5)
        for _ in range(1)
    )
    for city_key, court_id in (("highlands-ranch", "northridge-park"),
                               ("santa-monica", "ocean-park"), ("hoboken", "pier-a-park")):
        court = next(c for c in courts.get_courts() if c.id == court_id)
        weather.store(city_key, court.lat, court.lon, Forecast(periods, stamp))

    def refuse(*args, **kwargs):
        raise AssertionError("fetched despite fresh cache hits")

    monkeypatch.setattr(weather, "fetch_forecast", refuse)
    entries = get_conditions(comp_instant)
    assert all(e.available and e.verdict == "playable" for e in entries)
    assert entries[0].updated_at == "2026-11-17T17:39:00-07:00"


def test_malformed_courts_file_still_raises(tmp_path, monkeypatch, comp_instant):
    path = tmp_path / "courts.json"
    path.write_text(json.dumps({"courts": []}), encoding="utf-8")
    monkeypatch.setattr(courts, "court_data_path", lambda: path)
    courts._load_court_data.cache_clear()
    with pytest.raises(ImproperlyConfigured):
        get_conditions(comp_instant)
