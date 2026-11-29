import time as time_module
from datetime import datetime

import pytest
from django.core.cache import cache

from pages import courts
from tests.weather_stub import WeatherStub

COMP_NOW = "2026-11-17T17:40:00-07:00"


@pytest.fixture
def comp_instant():
    return datetime.fromisoformat(COMP_NOW)


@pytest.fixture(autouse=True)
def isolated_state(settings):
    """A clean forecast cache and court loader around every test."""
    settings.RALLY_NOW = COMP_NOW
    cache.clear()
    courts._load_court_data.cache_clear()
    yield
    cache.clear()
    courts._load_court_data.cache_clear()


@pytest.fixture
def process_tz(monkeypatch):
    """Set the process time zone; restore it afterwards."""

    def set_tz(name):
        monkeypatch.setenv("TZ", name)
        time_module.tzset()

    yield set_tz
    monkeypatch.undo()
    time_module.tzset()


@pytest.fixture
def weather_stub(settings):
    """Start a WeatherStub for a scenario and point WEATHER_URL at it."""
    started = []

    def start(scenario="ok"):
        stub = WeatherStub(scenario).start()
        started.append(stub)
        settings.WEATHER_URL = stub.url
        return stub

    yield start
    for stub in started:
        stub.stop()
