"""A small local stand-in for the National Weather Service, for tests.

Each ``WeatherStub`` serves one fixed scenario on 127.0.0.1 (there is no
control endpoint and no reset hook):

- ``ok`` (comp 04): Highlands Ranch 41 °F, "14 mph", 10 %; Santa Monica 66,
  "8 mph", 0; Hoboken 47, "9 mph", 70.
- ``weather-slow``: ``/points`` answers at once; each ``forecastHourly``
  response waits 2 s, with the ``ok`` values.
- ``weather-timeout``: every request waits 4 s.
- ``weather-fail-one`` (comp 06): Hoboken's ``/points`` returns HTTP 500.
- ``weather-fail-all`` (comp 07): every ``/points`` returns HTTP 500.

``/points/{lat},{lon}`` maps to a city by the nearest known court and returns
``forecastHourly = {url}/gridpoints/{CITY}/hourly``. The hourly response has
192 one-hour periods from 2026-11-16T00:00 local, at each city's standard
offset. ``hits`` counts requests per city and keeps the last User-Agent.
"""

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CITIES = {
    "CO": {
        "courts": [(39.5480, -104.9690), (39.5297, -104.9386)],
        "offset": -7,
        "values": (41, "14 mph", 10),
    },
    "CA": {
        "courts": [(34.0063, -118.4823), (34.0223, -118.4711)],
        "offset": -8,
        "values": (66, "8 mph", 0),
    },
    "NJ": {
        "courts": [(40.7370, -74.0283), (40.7425, -74.0306)],
        "offset": -5,
        "values": (47, "9 mph", 70),
    },
}
PERIOD_COUNT = 192
SLOW_HOURLY_SECONDS = 2.0
TIMEOUT_SECONDS = 4.0


def nearest_city(lat: float, lon: float) -> str:
    return min(
        CITIES,
        key=lambda city: min(
            (lat - c_lat) ** 2 + (lon - c_lon) ** 2 for c_lat, c_lon in CITIES[city]["courts"]
        ),
    )


def hourly_periods(city: str) -> list[dict]:
    info = CITIES[city]
    temp, wind, rain = info["values"]
    start = datetime(2026, 11, 16, tzinfo=timezone(timedelta(hours=info["offset"])))
    return [
        {
            "number": i + 1,
            "startTime": (start + timedelta(hours=i)).isoformat(),
            "endTime": (start + timedelta(hours=i + 1)).isoformat(),
            "temperature": temp,
            "temperatureUnit": "F",
            "windSpeed": wind,
            "probabilityOfPrecipitation": {"unitCode": "wmoUnit:percent", "value": rain},
        }
        for i in range(PERIOD_COUNT)
    ]


class WeatherStub:
    SCENARIOS = (
        "ok",
        "weather-slow",
        "weather-timeout",
        "weather-fail-one",
        "weather-fail-all",
    )

    def __init__(self, scenario: str = "ok"):
        if scenario not in self.SCENARIOS:
            raise ValueError(f"unknown weather stub scenario {scenario!r}")
        self.scenario = scenario
        self._lock = threading.Lock()
        self.hits = {
            "points": dict.fromkeys(CITIES, 0),
            "hourly": dict.fromkeys(CITIES, 0),
            "user_agent": dict.fromkeys(CITIES),
        }
        self.requests = []  # (endpoint, city, path, user_agent, accept), in order
        self._server = None
        self._thread = None

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> "WeatherStub":
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                try:
                    stub._handle(self)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # the client gave up (a timeout test)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._server.handle_error = lambda request, address: None
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._thread.join(timeout=5)
            self._server = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    def _record(self, endpoint, city, handler):
        agent = handler.headers.get("User-Agent")
        with self._lock:
            self.hits[endpoint][city] += 1
            self.hits["user_agent"][city] = agent
            self.requests.append(
                (endpoint, city, handler.path, agent, handler.headers.get("Accept"))
            )

    def _send(self, handler, status, body=None):
        payload = json.dumps(body if body is not None else {"status": status}).encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "application/geo+json")
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)

    def _handle(self, handler):
        parts = handler.path.split("?")[0].strip("/").split("/")
        if len(parts) == 2 and parts[0] == "points":
            lat, lon = (float(value) for value in parts[1].split(","))
            city = nearest_city(lat, lon)
            self._record("points", city, handler)
            if self.scenario == "weather-timeout":
                time.sleep(TIMEOUT_SECONDS)
            if self.scenario == "weather-fail-all" or (
                self.scenario == "weather-fail-one" and city == "NJ"
            ):
                return self._send(handler, 500)
            return self._send(
                handler,
                200,
                {"properties": {"forecastHourly": f"{self.url}/gridpoints/{city}/hourly"}},
            )
        if len(parts) == 3 and parts[0] == "gridpoints" and parts[2] == "hourly":
            city = parts[1]
            if city not in CITIES:
                return self._send(handler, 404)
            self._record("hourly", city, handler)
            if self.scenario == "weather-slow":
                time.sleep(SLOW_HOURLY_SECONDS)
            elif self.scenario == "weather-timeout":
                time.sleep(TIMEOUT_SECONDS)
            return self._send(handler, 200, {"properties": {"periods": hourly_periods(city)}})
        return self._send(handler, 404)
