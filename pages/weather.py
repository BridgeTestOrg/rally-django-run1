"""The National Weather Service client and its success-only forecast cache.

This is the app's only network boundary. ``fetch_forecast`` makes the two NWS
calls (``/points`` then ``forecastHourly``) with ``urllib.request`` under one
monotonic deadline that covers both calls, every allowed redirect, the
connect, and every socket read. ``WEATHER_URL``'s scheme, host and port are
the only origin it will contact; no key or credential is ever sent.

Only a validated, on-time forecast is cached, in Django's cache framework, so
a failed city is fetched again on the next request.
"""

import functools
import http.client
import io
import json
import logging
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urljoin, urlsplit

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

USER_AGENT = "Rally test app (hello@example.com)"
ACCEPT = "application/geo+json"
FETCH_BUDGET_SECONDS = 3.0
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_REDIRECTS = 3
READ_CHUNK_BYTES = 64 * 1024
FRESH_FOR = timedelta(minutes=10)
CACHE_TIMEOUT = 600
REDIRECT_CODES = (301, 302, 303, 307, 308)

_WIND = re.compile(r"\s*(\d+)(?:\s+to\s+(\d+))?\s+mph\s*\Z", re.IGNORECASE)


@dataclass(frozen=True)
class Period:
    start: datetime
    end: datetime
    temp_f: int
    wind_mph: int
    rain_pct: int


@dataclass(frozen=True)
class Forecast:
    periods: tuple[Period, ...]
    fetched_at: datetime


class WeatherFetchError(Exception):
    """A forecast fetch failed; ``stage`` names where ("points", "hourly", ...)."""

    def __init__(self, stage: str, message: str):
        super().__init__(f"{stage}: {message}")
        self.stage = stage


# The deadline


def _remaining(deadline: float, stage: str) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise WeatherFetchError(stage, "deadline passed")
    return left


class _DeadlineRaw(io.RawIOBase):
    """A socket reader that sets the time left as the timeout before each read.

    ``HTTPResponse`` reads headers and (chunked or sized) bodies through many
    small socket reads; bounding each one by the time left keeps the whole
    response inside the single deadline.
    """

    def __init__(self, sock, deadline: float):
        super().__init__()
        self._sock = sock
        self._io = sock.makefile("rb", buffering=0)
        self._deadline = deadline

    def readable(self):
        return True

    def readinto(self, buffer):
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("weather deadline passed")
        self._sock.settimeout(left)
        return self._io.readinto(buffer)

    def close(self):
        if not self.closed:
            self._io.close()
        super().close()


class _DeadlineSocket:
    """Gives ``HTTPResponse`` a deadline-bounded file in place of ``makefile``."""

    def __init__(self, sock, deadline: float):
        self._sock = sock
        self._deadline = deadline

    def makefile(self, mode="rb", *args, **kwargs):
        return io.BufferedReader(_DeadlineRaw(self._sock, self._deadline))


class _DeadlineResponse(http.client.HTTPResponse):
    def __init__(self, sock, *args, deadline: float, **kwargs):
        super().__init__(_DeadlineSocket(sock, deadline), *args, **kwargs)


class _DeadlineConnectionMixin:
    def __init__(self, *args, deadline: float, **kwargs):
        super().__init__(*args, **kwargs)
        self._deadline = deadline
        self.response_class = functools.partial(_DeadlineResponse, deadline=deadline)

    def connect(self):
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("weather deadline passed")
        self.timeout = left
        super().connect()


class _DeadlineHTTPConnection(_DeadlineConnectionMixin, http.client.HTTPConnection):
    pass


class _DeadlineHTTPSConnection(_DeadlineConnectionMixin, http.client.HTTPSConnection):
    pass


class _DeadlineHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, deadline: float):
        super().__init__()
        self._deadline = deadline

    def http_open(self, req):
        return self.do_open(
            functools.partial(_DeadlineHTTPConnection, deadline=self._deadline), req
        )


class _DeadlineHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, deadline: float):
        super().__init__()
        self._deadline = deadline

    def https_open(self, req):
        return self.do_open(
            functools.partial(_DeadlineHTTPSConnection, deadline=self._deadline),
            req,
            context=self._context,
        )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Surface every 3xx as an HTTPError so redirects are checked by hand."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _opener(deadline: float) -> urllib.request.OpenerDirector:
    # An empty ProxyHandler ignores ambient proxy settings, so requests go to
    # the checked origin only.
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _NoRedirect(),
        _DeadlineHTTPHandler(deadline),
        _DeadlineHTTPSHandler(deadline),
    )


# The origin


def _origin(url: str, stage: str) -> tuple[str, str, int]:
    """(scheme, host, effective port) of an http(s) URL without credentials."""
    if not isinstance(url, str) or not url or any(ch.isspace() or ord(ch) < 32 for ch in url):
        raise WeatherFetchError(stage, "malformed URL")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise WeatherFetchError(stage, "malformed URL") from exc
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise WeatherFetchError(stage, "URL is not http or https")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise WeatherFetchError(stage, "URL carries credentials")
    host = parts.hostname
    if not host:
        raise WeatherFetchError(stage, "URL has no host")
    return scheme, host, port or (443 if scheme == "https" else 80)


def _read_capped(response, stage: str) -> bytes:
    chunks = []
    total = 0
    while True:
        chunk = response.read(READ_CHUNK_BYTES)
        if not chunk:
            return b"".join(chunks)
        total += len(chunk)
        if total > MAX_RESPONSE_BYTES:
            raise WeatherFetchError(stage, "response too large")
        chunks.append(chunk)


def _open(opener, request, timeout):
    """Open one request (a seam for tests)."""
    return opener.open(request, timeout=timeout)


def _get_json(url: str, origin, deadline: float, stage: str):
    """GET ``url`` as JSON, following up to MAX_REDIRECTS same-origin redirects."""
    opener = _opener(deadline)
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        if _origin(current, stage) != origin:
            raise WeatherFetchError(stage, "URL is not on the WEATHER_URL origin")
        request = urllib.request.Request(
            current, headers={"User-Agent": USER_AGENT, "Accept": ACCEPT}, method="GET"
        )
        try:
            response = _open(opener, request, _remaining(deadline, stage))
        except urllib.error.HTTPError as err:
            try:
                if err.code in REDIRECT_CODES:
                    location = err.headers.get("Location") if err.headers else None
                    if not location:
                        raise WeatherFetchError(stage, f"HTTP {err.code} without Location")
                    current = urljoin(current, location)
                    continue
                raise WeatherFetchError(stage, f"HTTP {err.code}") from err
            finally:
                err.close()
        except WeatherFetchError:
            raise
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as exc:
            raise WeatherFetchError(stage, f"request failed ({type(exc).__name__})") from exc
        try:
            code = response.status
            if not 200 <= code < 300:
                raise WeatherFetchError(stage, f"HTTP {code}")
            try:
                body = _read_capped(response, stage)
            except WeatherFetchError:
                raise
            except (OSError, http.client.HTTPException, ValueError) as exc:
                raise WeatherFetchError(stage, f"read failed ({type(exc).__name__})") from exc
        finally:
            response.close()
        _remaining(deadline, stage)  # a body that finished late is a failure
        try:
            return json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise WeatherFetchError(stage, "invalid JSON") from exc
    raise WeatherFetchError(stage, "too many redirects")


# Parsing


def _get(obj, key, stage):
    if not isinstance(obj, dict) or key not in obj:
        raise WeatherFetchError(stage, f"missing {key!r}")
    return obj[key]


def _int(value, stage, field):
    if isinstance(value, bool) or not isinstance(value, int):
        raise WeatherFetchError(stage, f"{field} is not an integer")
    return value


def _timestamp(value, stage, field):
    if not isinstance(value, str):
        raise WeatherFetchError(stage, f"{field} is not a timestamp")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise WeatherFetchError(stage, f"{field} is not a timestamp") from exc
    if parsed.utcoffset() is None:
        raise WeatherFetchError(stage, f"{field} has no offset")
    return parsed


def wind_mph(value) -> int:
    """The largest number in an NWS ``windSpeed`` such as "10 to 15 mph"."""
    match = _WIND.match(value) if isinstance(value, str) else None
    if not match:
        raise WeatherFetchError("hourly", "windSpeed is malformed")
    return max(int(group) for group in match.groups() if group is not None)


def _period(raw, index) -> Period:
    stage = "hourly"
    where = f"periods[{index}]"
    start = _timestamp(_get(raw, "startTime", stage), stage, f"{where}.startTime")
    end = _timestamp(_get(raw, "endTime", stage), stage, f"{where}.endTime")
    if end.astimezone(UTC) <= start.astimezone(UTC):
        raise WeatherFetchError(stage, f"{where} ends before it starts")
    if _get(raw, "temperatureUnit", stage) != "F":
        raise WeatherFetchError(stage, f"{where}.temperatureUnit is not F")
    temp = _int(_get(raw, "temperature", stage), stage, f"{where}.temperature")
    wind = wind_mph(_get(raw, "windSpeed", stage))
    rain_raw = _get(_get(raw, "probabilityOfPrecipitation", stage), "value", stage)
    rain = 0 if rain_raw is None else _int(rain_raw, stage, f"{where}.rain")
    if not 0 <= rain <= 100:
        raise WeatherFetchError(stage, f"{where}.rain is out of range")
    return Period(start=start, end=end, temp_f=temp, wind_mph=wind, rain_pct=rain)


def fetch_forecast(lat: float, lon: float, weather_url: str, deadline: float) -> tuple[Period, ...]:
    """Fetch and validate the hourly forecast for a point. Raises on any failure.

    ``deadline`` is a ``time.monotonic()`` value; both calls, any redirects
    and every read must finish before it. Nothing is retried.
    """
    origin = _origin(weather_url, "points")
    points = _get_json(f"{weather_url}/points/{lat:.4f},{lon:.4f}", origin, deadline, "points")
    hourly_url = _get(_get(points, "properties", "points"), "forecastHourly", "points")
    if not isinstance(hourly_url, str):
        raise WeatherFetchError("points", "forecastHourly is not a URL")
    hourly = _get_json(hourly_url, origin, deadline, "hourly")
    raw_periods = _get(_get(hourly, "properties", "hourly"), "periods", "hourly")
    if not isinstance(raw_periods, list) or not raw_periods:
        raise WeatherFetchError("hourly", "no periods")
    return tuple(_period(raw, i) for i, raw in enumerate(raw_periods))


# The cache


def is_fresh(fetched_at: datetime, instant: datetime) -> bool:
    """True when ``fetched_at`` is at most 10 minutes before ``instant`` and not after it."""
    age = instant.astimezone(UTC) - fetched_at.astimezone(UTC)
    return timedelta(0) <= age <= FRESH_FOR


def cache_key(city_key: str) -> str:
    clock_key = settings.RALLY_NOW or "live"
    return f"rally:forecast:{city_key}:{clock_key}"


def read_cached(city_key: str, lat: float, lon: float, instant: datetime) -> Forecast | None:
    """A fresh cached forecast for these coordinates, or ``None`` (a miss)."""
    try:
        entry = cache.get(cache_key(city_key))
    except Exception as exc:
        logger.warning("Forecast cache read failed for %s (%s); treating as a miss.",
                       city_key, type(exc).__name__)
        return None
    if not isinstance(entry, dict):
        return None
    periods = entry.get("periods")
    fetched_at = entry.get("fetched_at")
    if (
        not isinstance(periods, (list, tuple))
        or not periods
        or not all(isinstance(period, Period) for period in periods)
        or not isinstance(fetched_at, datetime)
        or fetched_at.utcoffset() is None
        or entry.get("lat") != lat
        or entry.get("lon") != lon
        or not is_fresh(fetched_at, instant)
    ):
        return None
    return Forecast(periods=tuple(periods), fetched_at=fetched_at)


def store(city_key: str, lat: float, lon: float, forecast: Forecast) -> None:
    """Cache a successful forecast; a failed write is logged and ignored."""
    value = {
        "periods": list(forecast.periods),
        "fetched_at": forecast.fetched_at,
        "lat": lat,
        "lon": lon,
    }
    try:
        cache.set(cache_key(city_key), value, timeout=CACHE_TIMEOUT)
    except Exception as exc:
        logger.warning("Forecast cache write failed for %s (%s); using the forecast uncached.",
                       city_key, type(exc).__name__)


def get_forecast(city_key: str, lat: float, lon: float, instant: datetime) -> Forecast:
    """A fresh forecast for one city: from the cache, or fetched within 3 s.

    ``instant`` (the caller's clock reading) stamps a new fetch as
    ``fetched_at``. Only a success is stored. Raises ``WeatherFetchError``.
    """
    cached = read_cached(city_key, lat, lon, instant)
    if cached is not None:
        return cached
    deadline = time.monotonic() + FETCH_BUDGET_SECONDS
    periods = fetch_forecast(lat, lon, settings.WEATHER_URL, deadline)
    forecast = Forecast(periods=periods, fetched_at=instant)
    store(city_key, lat, lon, forecast)
    return forecast
