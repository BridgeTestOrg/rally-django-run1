"""Live conditions: each launch city's next open slot and its weather.

``get_conditions`` never raises for operational weather or cache failures: a
failed, late or uncovering forecast makes only that city unavailable (with its
``next_open`` kept). A malformed shipped ``data/courts.json`` is a
configuration error and still raises ``ImproperlyConfigured``.

Cache hits are read first; the misses are fetched in parallel under one 3 s
deadline. Late results are discarded, and only on-time successes are cached,
from the request thread after the wait.
"""

import logging
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import UTC, datetime

from django.conf import settings
from django.utils.text import slugify

from pages import weather
from pages.courts import LAUNCH_STATES, get_courts
from pages.schedule import NextOpen, next_open_for_city
from pages.verdict import Verdict, verdict
from pages.zoned import iso_with_offset

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ConditionsEntry:
    city: str
    state: str
    available: bool
    next_open: NextOpen | None
    temp_f: int | None
    wind_mph: int | None
    rain_pct: int | None
    verdict: Verdict | None
    updated_at: str | None  # ISO with the city's offset
    time_zone: str
    checked_at: str  # ISO with the city's offset


@dataclass
class _City:
    state: str
    city: str
    city_key: str
    time_zone: str
    next_open: NextOpen | None
    lat: float | None = None
    lon: float | None = None
    forecast: weather.Forecast | None = None


def _prepare(instant: datetime) -> list[_City]:
    courts = get_courts()  # outside the weather failure boundary
    by_id = {court.id: court for court in courts}
    cities = []
    for state in LAUNCH_STATES:
        group = [court for court in courts if court.state == state]
        next_open = next_open_for_city(group, instant)
        city = _City(
            state=state,
            city=group[0].city,
            city_key=slugify(group[0].city),
            time_zone=group[0].timezone,
            next_open=next_open,
        )
        if next_open is not None:
            court = by_id[next_open.court_id]
            city.lat, city.lon = court.lat, court.lon
        cities.append(city)
    return cities


def _fetch_misses(misses: list[_City], instant: datetime) -> None:
    """Fetch the misses in parallel; attach on-time successes and cache them."""
    deadline = time.monotonic() + weather.FETCH_BUDGET_SECONDS
    weather_url = settings.WEATHER_URL
    executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix="rally-weather")
    futures = {}
    try:
        for city in misses:
            try:
                future = executor.submit(
                    weather.fetch_forecast, city.lat, city.lon, weather_url, deadline
                )
            except Exception as exc:
                logger.warning("Weather fetch for %s could not start (%s).",
                               city.city, type(exc).__name__)
                continue
            futures[future] = city
        done, _ = wait(futures, timeout=max(0.0, deadline - time.monotonic()))
    finally:
        # Never wait for slow workers: their late results are discarded.
        executor.shutdown(wait=False, cancel_futures=True)

    for future, city in futures.items():
        if future not in done:
            logger.warning("Weather for %s timed out after %.0f s.",
                           city.city, weather.FETCH_BUDGET_SECONDS)
            continue
        exc = future.exception(timeout=0)
        if exc is not None:
            stage = getattr(exc, "stage", "fetch")
            logger.warning("Weather for %s failed at %s (%s).",
                           city.city, stage, type(exc).__name__)
            continue
        forecast = weather.Forecast(periods=future.result(timeout=0), fetched_at=instant)
        weather.store(city.city_key, city.lat, city.lon, forecast)
        city.forecast = forecast


def _covering(forecast: weather.Forecast, slot_start: datetime):
    at = slot_start.astimezone(UTC)
    for period in forecast.periods:
        if period.start.astimezone(UTC) <= at < period.end.astimezone(UTC):
            return period
    return None


def _entry(city: _City, instant: datetime) -> ConditionsEntry:
    unavailable = ConditionsEntry(
        city=city.city,
        state=city.state,
        available=False,
        next_open=city.next_open,
        temp_f=None,
        wind_mph=None,
        rain_pct=None,
        verdict=None,
        updated_at=None,
        time_zone=city.time_zone,
        checked_at=iso_with_offset(instant, city.time_zone),
    )
    if city.next_open is None or city.forecast is None:
        return unavailable
    period = _covering(city.forecast, datetime.fromisoformat(city.next_open.time))
    if period is None:
        logger.warning("Weather for %s does not cover the next open slot.", city.city)
        return unavailable
    return ConditionsEntry(
        city=city.city,
        state=city.state,
        available=True,
        next_open=city.next_open,
        temp_f=period.temp_f,
        wind_mph=period.wind_mph,
        rain_pct=period.rain_pct,
        verdict=verdict(period.temp_f, period.wind_mph, period.rain_pct),
        updated_at=iso_with_offset(city.forecast.fetched_at, city.time_zone),
        time_zone=city.time_zone,
        checked_at=iso_with_offset(instant, city.time_zone),
    )


def get_conditions(instant: datetime) -> list[ConditionsEntry]:
    """One entry per launch city, in CO, CA, NJ order."""
    cities = _prepare(instant)
    misses = []
    for city in cities:
        if city.next_open is None:
            continue  # nothing to fetch for
        city.forecast = weather.read_cached(city.city_key, city.lat, city.lon, instant)
        if city.forecast is None:
            misses.append(city)
    if misses:
        _fetch_misses(misses, instant)
    return [_entry(city, instant) for city in cities]
