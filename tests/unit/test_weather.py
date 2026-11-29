import io
import json
import socket
import threading
import time
import urllib.error
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from django.core.cache import cache

from pages import weather
from pages.weather import Period, WeatherFetchError, fetch_forecast, is_fresh, wind_mph

CO = (39.5480, -104.9690)


def deadline(seconds=3.0):
    return time.monotonic() + seconds


def period(**overrides):
    base = {
        "startTime": "2026-11-17T18:00:00-07:00",
        "endTime": "2026-11-17T19:00:00-07:00",
        "temperature": 41,
        "temperatureUnit": "F",
        "windSpeed": "14 mph",
        "probabilityOfPrecipitation": {"unitCode": "wmoUnit:percent", "value": 10},
    }
    base.update(overrides)
    return base


class FakeResponse(io.BytesIO):
    def __init__(self, body, status=200):
        super().__init__(body if isinstance(body, bytes) else json.dumps(body).encode())
        self.status = status


@pytest.fixture
def fake_nws(monkeypatch):
    """Serve canned bodies through the client's open seam, keeping every response."""
    state = {"hourly": None, "opened": [], "responses": []}

    def fake_open(opener, request, timeout):
        state["opened"].append((request.full_url, dict(request.header_items()), timeout))
        if "/points/" in request.full_url:
            body = {"properties": {"forecastHourly": "https://nws.test/gridpoints/X/hourly"}}
        else:
            body = state["hourly"]
        if isinstance(body, Exception):
            raise body
        response = body if isinstance(body, FakeResponse) else FakeResponse(body)
        state["responses"].append(response)
        return response

    monkeypatch.setattr(weather, "_open", fake_open)
    return state


def fetch_fake(state, hourly):
    state["hourly"] = hourly
    return fetch_forecast(*CO, "https://nws.test", deadline())


# Requests


def test_both_calls_send_the_headers_and_coordinates(weather_stub):
    stub = weather_stub("ok")
    periods = fetch_forecast(*CO, stub.url, deadline())
    assert len(periods) == 192
    assert [r[0] for r in stub.requests] == ["points", "hourly"]
    assert stub.requests[0][2] == "/points/39.5480,-104.9690"
    assert stub.requests[1][2] == "/gridpoints/CO/hourly"
    assert {r[3] for r in stub.requests} == {"Rally test app (hello@example.com)"}
    assert {r[4] for r in stub.requests} == {"application/geo+json"}
    assert stub.hits["user_agent"]["CO"] == "Rally test app (hello@example.com)"


def test_normalized_periods(weather_stub):
    stub = weather_stub("ok")
    first = fetch_forecast(*CO, stub.url, deadline())[0]
    assert first == Period(
        start=datetime.fromisoformat("2026-11-16T00:00:00-07:00"),
        end=datetime.fromisoformat("2026-11-16T01:00:00-07:00"),
        temp_f=41, wind_mph=14, rain_pct=10,
    )  # fmt: skip


def test_no_credentials_or_proxy(weather_stub, monkeypatch):
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")  # would fail if used
    stub = weather_stub("ok")
    fetch_forecast(*CO, stub.url, deadline())
    assert stub.hits["points"]["CO"] == 1


# Normalization


@pytest.mark.parametrize(
    "value, expected",
    [("14 mph", 14), ("10 to 15 mph", 15), ("0 mph", 0), ("5 to 10 MPH", 10), ("20 to 9 mph", 20)],
)
def test_wind_takes_the_largest_number(value, expected):
    assert wind_mph(value) == expected


@pytest.mark.parametrize("value", ["", "breezy", "mph", "-5 mph", "10 knots", "10 to mph", None, 10])
def test_malformed_wind_is_rejected(value):
    with pytest.raises(WeatherFetchError):
        wind_mph(value)


def test_wind_range_and_null_rain_through_the_client(fake_nws):
    hourly = {"properties": {"periods": [period(
        windSpeed="10 to 15 mph", probabilityOfPrecipitation={"value": None},
    )]}}  # fmt: skip
    (result,) = fetch_fake(fake_nws, hourly)
    assert (result.wind_mph, result.rain_pct) == (15, 0)


MALFORMED_HOURLY = {
    "invalid JSON": FakeResponse(b"{not json"),
    "no properties": {"type": "Feature"},
    "no periods": {"properties": {}},
    "empty periods": {"properties": {"periods": []}},
    "periods not a list": {"properties": {"periods": {}}},
    "naive start": {"properties": {"periods": [period(startTime="2026-11-17T18:00:00")]}},
    "bad timestamp": {"properties": {"periods": [period(endTime="tomorrow")]}},
    "end before start": {"properties": {"periods": [period(endTime="2026-11-17T17:00:00-07:00")]}},
    "zero length": {"properties": {"periods": [period(endTime="2026-11-18T01:00:00+00:00")]}},
    "celsius": {"properties": {"periods": [period(temperatureUnit="C")]}},
    "temperature string": {"properties": {"periods": [period(temperature="41")]}},
    "temperature boolean": {"properties": {"periods": [period(temperature=True)]}},
    "temperature float": {"properties": {"periods": [period(temperature=41.5)]}},
    "missing temperature": {"properties": {"periods": [
        {k: v for k, v in period().items() if k != "temperature"}
    ]}},
    "rain over 100": {"properties": {"periods": [period(probabilityOfPrecipitation={"value": 101})]}},
    "rain negative": {"properties": {"periods": [period(probabilityOfPrecipitation={"value": -1})]}},
    "rain boolean": {"properties": {"periods": [period(probabilityOfPrecipitation={"value": False})]}},
    "rain value missing": {"properties": {"periods": [period(probabilityOfPrecipitation={})]}},
    "rain missing": {"properties": {"periods": [
        {k: v for k, v in period().items() if k != "probabilityOfPrecipitation"}
    ]}},
    "bad wind": {"properties": {"periods": [period(windSpeed="calm")]}},
    "not found": FakeResponse({"status": 404}, status=404),
}


@pytest.mark.parametrize("case", sorted(MALFORMED_HOURLY))
def test_malformed_forecasts_raise(fake_nws, case):
    with pytest.raises(WeatherFetchError) as excinfo:
        fetch_fake(fake_nws, MALFORMED_HOURLY[case])
    assert excinfo.value.stage == "hourly"
    assert all(response.closed for response in fake_nws["responses"])


def test_non_2xx_points_raises(weather_stub):
    stub = weather_stub("weather-fail-all")
    with pytest.raises(WeatherFetchError, match="HTTP 500") as excinfo:
        fetch_forecast(*CO, stub.url, deadline())
    assert excinfo.value.stage == "points"
    assert stub.hits["points"]["CO"] == 1  # no retry
    assert stub.hits["hourly"]["CO"] == 0


def test_http_error_responses_are_closed(fake_nws):
    body = io.BytesIO(b"boom")
    error = urllib.error.HTTPError("https://nws.test/x", 503, "down", {}, body)
    with pytest.raises(WeatherFetchError, match="HTTP 503"):
        fetch_fake(fake_nws, error)
    assert body.closed


def test_successful_responses_are_closed(fake_nws):
    fetch_fake(fake_nws, {"properties": {"periods": [period()]}})
    assert len(fake_nws["responses"]) == 2
    assert all(response.closed for response in fake_nws["responses"])


def test_response_size_cap(fake_nws, monkeypatch):
    monkeypatch.setattr(weather, "MAX_RESPONSE_BYTES", 200)
    hourly = {"properties": {"periods": [period() for _ in range(10)]}}
    with pytest.raises(WeatherFetchError, match="too large"):
        fetch_fake(fake_nws, hourly)
    assert all(response.closed for response in fake_nws["responses"])


# Origin and redirects


class Server:
    """A tiny HTTP server answering each path from a route table."""

    def __init__(self, routes):
        self.routes = routes
        self.hits = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                outer.hits.append(self.path)
                status, headers, body = outer.routes(self.path, outer)
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                payload = json.dumps(body).encode() if body is not None else b""
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        ).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def servers():
    started = []

    def start(routes):
        server = Server(routes)
        started.append(server)
        return server

    yield start
    for server in started:
        server.stop()


HOURLY_OK = {"properties": {"periods": [period()]}}


def test_same_origin_relative_redirects_are_followed(servers):
    def routes(path, server):
        if path.startswith("/points/"):
            return 301, {"Location": "/moved/points"}, None
        if path == "/moved/points":
            return 200, {}, {"properties": {"forecastHourly": f"{server.url}/hourly"}}
        if path == "/hourly":
            return 307, {"Location": f"{server.url}/final"}, None
        return 200, {}, HOURLY_OK

    server = servers(routes)
    assert len(fetch_forecast(*CO, server.url, deadline())) == 1
    assert server.hits == ["/points/39.5480,-104.9690", "/moved/points", "/hourly", "/final"]


def test_off_origin_redirect_is_rejected_unopened(servers):
    other = servers(lambda path, server: (200, {}, HOURLY_OK))
    server = servers(lambda path, s: (302, {"Location": f"{other.url}/points"}, None))
    with pytest.raises(WeatherFetchError, match="origin"):
        fetch_forecast(*CO, server.url, deadline())
    assert other.hits == []


@pytest.mark.parametrize(
    "hourly_url",
    [
        "{other}/hourly",  # another port
        "http://localhost:{port}/hourly",  # another host name
        "https://127.0.0.1:{port}/hourly",  # another scheme
        "http://user:secret@127.0.0.1:{port}/hourly",  # credentials
        "http://[::1/hourly",  # malformed
        "ftp://127.0.0.1/hourly",
        "/relative/hourly",
    ],
)
def test_off_origin_or_malformed_hourly_url_is_rejected(servers, hourly_url):
    other = servers(lambda path, server: (200, {}, HOURLY_OK))

    def routes(path, server):
        url = hourly_url.format(other=other.url, port=server.httpd.server_address[1])
        return 200, {}, {"properties": {"forecastHourly": url}}

    server = servers(routes)
    with pytest.raises(WeatherFetchError) as excinfo:
        fetch_forecast(*CO, server.url, deadline())
    assert excinfo.value.stage == "hourly"
    assert server.hits == ["/points/39.5480,-104.9690"]
    assert other.hits == []


def test_redirect_loops_stop(servers):
    server = servers(lambda path, s: (302, {"Location": "/again"}, None))
    with pytest.raises(WeatherFetchError, match="too many redirects"):
        fetch_forecast(*CO, server.url, deadline())
    assert len(server.hits) == weather.MAX_REDIRECTS + 1


@pytest.mark.parametrize("weather_url", ["", "nws.test", "http://user@nws.test", "http://nws.test:99999"])
def test_bad_weather_url_is_a_failure(weather_url, fake_nws):
    with pytest.raises(WeatherFetchError):
        fetch_forecast(*CO, weather_url, deadline())
    assert fake_nws["opened"] == []


# The deadline


def test_a_slow_points_call_is_cut_off_at_the_deadline(weather_stub):
    stub = weather_stub("weather-timeout")  # every request waits 4 s
    started = time.monotonic()
    with pytest.raises(WeatherFetchError):
        fetch_forecast(*CO, stub.url, started + 3.0)
    elapsed = time.monotonic() - started
    assert 2.9 <= elapsed < 3.5
    assert stub.hits["points"]["CO"] == 1  # no retry


def test_one_deadline_covers_both_calls(servers):
    def routes(path, server):
        time.sleep(0.6)
        if path.startswith("/points/"):
            return 200, {}, {"properties": {"forecastHourly": f"{server.url}/hourly"}}
        return 200, {}, HOURLY_OK

    server = servers(routes)
    started = time.monotonic()
    with pytest.raises(WeatherFetchError) as excinfo:
        fetch_forecast(*CO, server.url, started + 1.0)  # each call alone would fit
    assert excinfo.value.stage == "hourly"
    assert time.monotonic() - started < 1.5


@pytest.fixture
def trickle_server():
    """Sends headers at once, then the body one byte every 0.2 s."""
    listener = socket.create_server(("127.0.0.1", 0))
    stop = threading.Event()

    def serve():
        listener.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                continue
            with conn:
                conn.recv(65536)
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n")
                for _ in range(100):
                    if stop.is_set():
                        break
                    try:
                        conn.sendall(b" ")
                    except OSError:
                        break
                    time.sleep(0.2)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    stop.set()
    thread.join(timeout=5)
    listener.close()


def test_incremental_body_reads_share_the_deadline(trickle_server):
    # Every single read succeeds well inside a per-read timeout; only a
    # deadline applied to each read in turn stops the 20 s body.
    started = time.monotonic()
    with pytest.raises(WeatherFetchError):
        fetch_forecast(*CO, trickle_server, started + 1.0)
    assert time.monotonic() - started < 1.6


def test_a_passed_deadline_opens_nothing(fake_nws):
    with pytest.raises(WeatherFetchError, match="deadline"):
        fetch_forecast(*CO, "https://nws.test", time.monotonic() - 1)
    assert fake_nws["opened"] == []


def test_open_timeout_is_the_time_left(fake_nws):
    fetch_fake(fake_nws, HOURLY_OK)
    timeouts = [timeout for _, _, timeout in fake_nws["opened"]]
    assert all(0 < timeout <= 3.0 for timeout in timeouts)
    assert timeouts[1] <= timeouts[0]


# Freshness and the cache


def test_is_fresh_edges():
    fetched = datetime.fromisoformat("2026-11-17T17:30:00-07:00")
    assert is_fresh(fetched, fetched)
    assert is_fresh(fetched, fetched + timedelta(minutes=10))
    assert not is_fresh(fetched, fetched + timedelta(minutes=10, seconds=1))
    assert not is_fresh(fetched, fetched - timedelta(seconds=1))  # in the future
    # Zones do not matter, only instants.
    assert is_fresh(fetched, datetime.fromisoformat("2026-11-17T19:40:00-05:00"))


def test_get_forecast_caches_only_success(weather_stub, comp_instant):
    stub = weather_stub("ok")
    first = weather.get_forecast("highlands-ranch", *CO, comp_instant)
    assert first.fetched_at == comp_instant
    again = weather.get_forecast("highlands-ranch", *CO, comp_instant + timedelta(minutes=10))
    assert again.fetched_at == comp_instant
    assert stub.hits["points"]["CO"] == 1
    entry = cache.get("rally:forecast:highlands-ranch:2026-11-17T17:40:00-07:00")
    assert set(entry) == {"periods", "fetched_at", "lat", "lon"}
    assert (entry["lat"], entry["lon"]) == CO


def test_cache_key_uses_the_clock_override(settings):
    settings.RALLY_NOW = "2026-11-17T17:40:00-07:00"
    assert weather.cache_key("hoboken") == "rally:forecast:hoboken:2026-11-17T17:40:00-07:00"
    settings.RALLY_NOW = None
    assert weather.cache_key("hoboken") == "rally:forecast:hoboken:live"


def test_misses_stale_future_clock_and_coordinates(weather_stub, comp_instant, settings):
    stub = weather_stub("ok")
    weather.get_forecast("highlands-ranch", *CO, comp_instant)
    assert weather.read_cached("highlands-ranch", *CO, comp_instant + timedelta(minutes=11)) is None
    assert weather.read_cached("highlands-ranch", *CO, comp_instant - timedelta(seconds=1)) is None
    assert weather.read_cached("highlands-ranch", 39.5297, -104.9386, comp_instant) is None
    assert weather.read_cached("highlands-ranch", *CO, comp_instant) is not None
    settings.RALLY_NOW = "2026-11-17T17:41:00-07:00"
    assert weather.read_cached("highlands-ranch", *CO, comp_instant) is None
    weather.get_forecast("highlands-ranch", 39.5297, -104.9386, comp_instant)
    assert stub.hits["points"]["CO"] == 2


def test_unusable_cache_entries_are_misses(comp_instant):
    key = weather.cache_key("highlands-ranch")
    for junk in ["text", {"periods": []}, {"periods": ["x"], "fetched_at": comp_instant,
                                           "lat": CO[0], "lon": CO[1]}]:
        cache.set(key, junk)
        assert weather.read_cached("highlands-ranch", *CO, comp_instant) is None


def test_failures_are_not_cached(weather_stub, comp_instant):
    stub = weather_stub("weather-fail-all")
    for _ in range(2):
        with pytest.raises(WeatherFetchError):
            weather.get_forecast("highlands-ranch", *CO, comp_instant)
    assert cache.get(weather.cache_key("highlands-ranch")) is None
    assert stub.hits["points"]["CO"] == 2


def test_cache_read_failure_is_a_logged_miss(weather_stub, comp_instant, monkeypatch, caplog):
    weather_stub("ok")

    def broken_get(*args, **kwargs):
        raise ConnectionError("cache down")

    monkeypatch.setattr(cache, "get", broken_get)
    forecast = weather.get_forecast("highlands-ranch", *CO, comp_instant)
    assert forecast.periods
    assert any("cache read failed" in record.getMessage() for record in caplog.records)


def test_cache_write_failure_still_returns_the_forecast(weather_stub, comp_instant, monkeypatch,
                                                        caplog):
    weather_stub("ok")

    def broken_set(*args, **kwargs):
        raise ConnectionError("cache down")

    monkeypatch.setattr(cache, "set", broken_set)
    forecast = weather.get_forecast("highlands-ranch", *CO, comp_instant)
    assert len(forecast.periods) == 192
    messages = [record.getMessage() for record in caplog.records]
    assert any("cache write failed for highlands-ranch" in message for message in messages)
