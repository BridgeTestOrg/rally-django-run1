"""Route tests for /api/courts and /api/conditions against a live server.

Each test runs the app on pytest-django's ``live_server`` with ``RALLY_NOW``
at the comp clock and ``WEATHER_URL`` pointed at a local ``WeatherStub``
scenario, then calls the routes over real HTTP. No outside service is
contacted.
"""

import json
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from django.core.cache import cache

from pages import courts
from tests.weather_stub import WeatherStub

COMP_NOW = "2026-11-17T17:40:00-07:00"
UA = "Rally test app (hello@example.com)"
COURT_KEYS = {
    "id", "name", "city", "state", "timezone", "courts", "lights", "parking",
    "openNow", "status", "closedReason", "slots",
}  # fmt: skip
CONDITION_KEYS = {
    "city", "state", "available", "nextOpen", "tempF", "windMph", "rainPct", "verdict",
    "updatedAt",
}  # fmt: skip
ALL_IDS = [
    "northridge-park", "redstone-park", "ocean-park",
    "memorial-park", "pier-a-park", "church-square-park",
]  # fmt: skip
EXPECTED_OK = [
    {"city": "Highlands Ranch", "state": "CO", "available": True,
     "nextOpen": {"courtId": "northridge-park", "time": "2026-11-17T18:00:00-07:00"},
     "tempF": 41, "windMph": 14, "rainPct": 10, "verdict": "breezy",
     "updatedAt": "2026-11-17T17:40:00-07:00"},
    {"city": "Santa Monica", "state": "CA", "available": True,
     "nextOpen": {"courtId": "ocean-park", "time": "2026-11-17T17:00:00-08:00"},
     "tempF": 66, "windMph": 8, "rainPct": 0, "verdict": "playable",
     "updatedAt": "2026-11-17T16:40:00-08:00"},
    {"city": "Hoboken", "state": "NJ", "available": True,
     "nextOpen": {"courtId": "pier-a-park", "time": "2026-11-17T20:30:00-05:00"},
     "tempF": 47, "windMph": 9, "rainPct": 70, "verdict": "not_today",
     "updatedAt": "2026-11-17T19:40:00-05:00"},
]  # fmt: skip
NEXT_OPEN = [entry["nextOpen"] for entry in EXPECTED_OK]


@pytest.fixture(scope="session")
def django_db_modify_db_settings(django_db_modify_db_settings_parallel_suffix):
    # live_server needs the test database; its git-ignored directory
    # (settings DATABASES TEST NAME) may not exist in a fresh checkout.
    from django.conf import settings

    Path(settings.DATABASES["default"]["TEST"]["NAME"]).parent.mkdir(parents=True, exist_ok=True)


@pytest.fixture
def scenario(request):
    marker = request.node.get_closest_marker("weather")
    return marker.args[0] if marker else "ok"


@pytest.fixture
def stub(scenario, settings, live_server):
    settings.RALLY_NOW = COMP_NOW
    cache.clear()
    courts._load_court_data.cache_clear()
    weather = WeatherStub(scenario).start()
    settings.WEATHER_URL = weather.url
    yield weather
    weather.stop()
    cache.clear()


def get(live_server, path, method="GET"):
    request = urllib.request.Request(live_server.url + path, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=10) as response:
            body = response.read()
            return response.status, response.headers, json.loads(body) if body else None
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.headers, None


def entries_by_id(entries):
    return {entry["id"]: entry for entry in entries}


# /api/courts


def test_courts_at_comp_time(live_server, stub):
    status, headers, entries = get(live_server, "/api/courts")
    assert status == 200
    assert headers["Content-Type"] == "application/json"
    assert [entry["id"] for entry in entries] == ALL_IDS
    assert all(set(entry) == COURT_KEYS for entry in entries)
    assert all(set(entry["slots"]) == {"today", "tomorrow", "sat"} for entry in entries)
    by_id = entries_by_id(entries)
    church = by_id["church-square-park"]
    assert church["openNow"] is False
    assert church["status"] == "Closed now · opens 7 am"
    assert church["slots"]["today"] == []
    northridge = by_id["northridge-park"]
    assert northridge["status"] == "Open until 10 pm"
    assert northridge["slots"]["today"] == ["18:00", "20:30"]
    assert by_id["redstone-park"]["openNow"] is True
    assert by_id["redstone-park"]["slots"]["today"] == []
    assert all(by_id[i]["openNow"] for i in ALL_IDS if i != "church-square-park")
    assert northridge == {
        "id": "northridge-park", "name": "Northridge Park", "city": "Highlands Ranch",
        "state": "CO", "timezone": "America/Denver", "courts": 4, "lights": True,
        "parking": True, "openNow": True, "status": "Open until 10 pm", "closedReason": None,
        "slots": {"today": ["18:00", "20:30"], "tomorrow": ["07:30", "17:00"],
                  "sat": ["09:00", "14:00"]},
    }  # fmt: skip
    assert sum(stub.hits["points"].values()) == 0  # courts never fetch weather


def test_courts_state_filter(live_server, stub):
    _, _, entries = get(live_server, "/api/courts?state=CA")
    assert [entry["id"] for entry in entries] == ["ocean-park", "memorial-park"]
    assert entries[1]["slots"]["sat"] == []


def test_courts_day_does_not_filter(live_server, stub):
    _, _, plain = get(live_server, "/api/courts")
    _, _, saturday = get(live_server, "/api/courts?day=sat")
    assert saturday == plain


def test_courts_time_narrows_lists(live_server, stub):
    _, _, entries = get(live_server, "/api/courts?time=eve")
    assert [entry["id"] for entry in entries] == ALL_IDS
    for entry in entries:
        for starts in entry["slots"].values():
            assert all(start >= "17:00" for start in starts)


def test_courts_must_haves_and_invalid_values(live_server, stub):
    _, _, entries = get(live_server, "/api/courts?lights=1&parking=1")
    assert [entry["id"] for entry in entries] == ["northridge-park", "memorial-park"]
    _, _, fallback = get(live_server, "/api/courts?state=TX&lights=yes&time=noon")
    assert [entry["id"] for entry in fallback] == ALL_IDS


# Routing


@pytest.mark.parametrize("path", ["/api/courts", "/api/conditions"])
def test_slashless_get_answers_directly(live_server, stub, path):
    status, headers, _ = get(live_server, path)
    assert status == 200
    assert "no-cache" in headers["Cache-Control"]


@pytest.mark.parametrize("path", ["/api/courts", "/api/conditions"])
@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE"])
def test_other_methods_are_rejected(live_server, stub, client, path, method):
    # Over real HTTP the CSRF middleware refuses an unsafe method first (403).
    status, _, _ = get(live_server, path, method=method)
    assert status in (403, 405)
    # With CSRF out of the way (the test client), the view itself answers 405.
    assert client.generic(method, path).status_code == 405
    assert client.head(path).status_code == 405
    assert sum(stub.hits["points"].values()) == 0


# /api/conditions


def test_conditions_ok(live_server, stub):
    status, _, entries = get(live_server, "/api/conditions")
    assert status == 200
    assert entries == EXPECTED_OK
    assert all(set(entry) == CONDITION_KEYS for entry in entries)
    assert stub.hits["user_agent"] == {"CO": UA, "CA": UA, "NJ": UA}
    assert stub.hits["points"] == {"CO": 1, "CA": 1, "NJ": 1}
    assert stub.hits["hourly"] == {"CO": 1, "CA": 1, "NJ": 1}
    # A second request within 10 minutes is served from the cache.
    _, _, again = get(live_server, "/api/conditions")
    assert again == EXPECTED_OK
    assert stub.hits["points"] == {"CO": 1, "CA": 1, "NJ": 1}


@pytest.mark.weather("weather-fail-one")
def test_conditions_fail_one_and_retry(live_server, stub):
    for request_number in (1, 2):
        status, _, entries = get(live_server, "/api/conditions")
        assert status == 200
        assert entries[:2] == EXPECTED_OK[:2]
        assert entries[2] == {
            "city": "Hoboken", "state": "NJ", "available": False,
            "nextOpen": {"courtId": "pier-a-park", "time": "2026-11-17T20:30:00-05:00"},
            "tempF": None, "windMph": None, "rainPct": None, "verdict": None,
            "updatedAt": None,
        }  # fmt: skip
        assert stub.hits["points"] == {"CO": 1, "CA": 1, "NJ": request_number}


@pytest.mark.weather("weather-fail-all")
def test_conditions_fail_all(live_server, stub):
    status, _, entries = get(live_server, "/api/conditions")
    assert status == 200
    assert [entry["city"] for entry in entries] == ["Highlands Ranch", "Santa Monica", "Hoboken"]
    assert [entry["nextOpen"] for entry in entries] == NEXT_OPEN
    for entry in entries:
        assert entry["available"] is False
        assert [entry[k] for k in ("tempF", "windMph", "rainPct", "verdict", "updatedAt")] == [
            None, None, None, None, None,
        ]  # fmt: skip


@pytest.mark.weather("weather-timeout")
def test_conditions_timeout_is_parallel_and_retried(live_server, stub):
    get(live_server, "/api/courts")  # warm up the server and the catalog
    started = time.monotonic()
    status, _, entries = get(live_server, "/api/conditions")
    elapsed_ms = (time.monotonic() - started) * 1000
    assert status == 200
    assert elapsed_ms < 4000  # one city after another would take at least 9 s
    assert all(entry["available"] is False for entry in entries)
    assert [entry["nextOpen"] for entry in entries] == NEXT_OPEN
    get(live_server, "/api/conditions")
    assert stub.hits["points"] == {"CO": 2, "CA": 2, "NJ": 2}
