# RDJ-3: Courts and weather

## What changed

Rally's server-side data layer, in the `pages` app, with two JSON routes:

- the six-court catalog (`data/courts.json`) and its validated loader;
- court-local time helpers, schedule logic (hours, closures, slots, status,
  next open slot), the finder filter parser and the two court queries;
- the verdict rules;
- a National Weather Service (NWS) client with a single 3 s budget per city
  and a success-only, coordinate-bound cache in Django's cache framework;
- the conditions service, which fetches the three cities in parallel;
- `GET /api/courts` and `GET /api/conditions`.

The page at `/` is unchanged: it does not read court data or fetch weather.
The Live and Finder tickets render on top of the contracts below.

## Why

Live conditions and the Court finder need one tested source for "what is open
when, in each court's own time zone" and "what is the weather for the next open
slot", and the outside test suite needs the documented JSON API.

## How it works

- **Catalog** (`pages/courts.py`). The only reader of `data/courts.json`, a
  byte-for-byte copy of the brief's file. It is loaded once per process
  (`functools.cache`, behind a lock) and validated: the root, unique ids,
  identity fields, a known IANA time zone, finite in-range coordinates, a
  positive court count, real booleans, all seven weekday keys with 24-hour
  `HH:MM` starts, closure dates and reasons (no duplicate date), the three
  launch states (one city and zone each), and `openingHours` as 07:00–22:00
  with lights and 07:00–19:00 without. Every slot must start at or after
  opening and before that court's close. A violation raises
  `ImproperlyConfigured`; the `pages.E002` system check makes
  `manage.py check` fail. `get_courts()` returns the courts in file order;
  `OPENING_HOURS` is resolved lazily so importing the module never reads the
  file.
- **Zoned time** (`pages/zoned.py`, zoneinfo only). `local_parts`,
  `zoned_instant` (a fall-back time uses its first occurrence; a time in a
  spring-forward gap moves to the moment the clocks jump, for example 02:30 →
  03:00), `iso_with_offset` (always a numeric offset, never `Z`) and
  `add_local_days` (calendar days, never 24-hour multiples).
- **Schedule** (`pages/schedule.py`, no clock, cache, network or loader
  import). `hours`, `closure_on`, `target_date`, `slots_for` (on the local
  today only slots strictly after the instant, to the second), `open_now`,
  `status` (closure, closed now, open until, before opening, other day) and
  `next_open_for_city` (local days 0–7, closures skipped, ties to file order).
  Instants are compared in UTC. Copy comes from `content.finder`.
- **Filters** (`pages/filters.py`). `parse_filters` takes a `QueryDict`
  (first value of a repeated key) or a dict; invalid values fall back to
  `all/today/any/False/False`, and `lights`/`parking` are true only for `"1"`.
  `in_time_bucket`: `am` before 12:00, `pm` 12:00–16:59, `eve` 17:00 on.
- **Queries** (`pages/courts.py`). `query_courts` (the finder) keeps closed
  rows with no slots and drops courts with no slot left in the bucket; `count`
  is the open rows. `courts_api` lists every court matching state, lights and
  parking, with `today`, `tomorrow` and `sat` lists always present; `day` is
  validated but ignored.
- **Verdict** (`pages/verdict.py`). `not_today` for wind ≥ 18, rain ≥ 60 or
  temp < 40; else `playable` for wind < 12 and rain < 30; else `breezy`.
- **NWS client** (`pages/weather.py`, the only network boundary).
  `fetch_forecast(lat, lon, weather_url, deadline)` calls
  `{WEATHER_URL}/points/{lat:.4f},{lon:.4f}` and then `forecastHourly`, with
  `User-Agent: Rally test app (hello@example.com)` and
  `Accept: application/geo+json`. One `time.monotonic()` deadline covers both
  calls: the connect timeout and every socket read are set to the time left,
  bodies are capped at 4 MiB, responses are always closed, and a result that
  finishes late is a failure. Only `WEATHER_URL`'s scheme, host and port may
  be contacted: `forecastHourly` and every redirect (at most 3) are checked,
  and malformed or credentialed URLs are rejected. Ambient proxies are
  ignored. Periods are validated (aware, increasing bounds, °F, integer
  values, rain 0–100); `windSpeed` "10 to 15 mph" gives 15, and a null rain
  value counts as 0. Nothing is retried.
- **Cache**. Key `rally:forecast:{city_key}:{clock_key}` (`clock_key` is the
  raw `RALLY_NOW` or `live`); value `periods`, `fetched_at`, `lat`, `lon`,
  `timeout=600`. A hit is used only when it is fresh (`is_fresh`: 0 to 10
  minutes old) and its coordinates match the current next-open court. A cache
  read error is a miss; a write error is logged and the forecast is still
  used. Only successes are stored, stamped with the request's clock instant.
- **Conditions** (`pages/conditions.py`). `get_conditions(instant)` returns
  CO, CA, NJ. Cache hits are read first; misses run on a
  `ThreadPoolExecutor(max_workers=3)` under one 3 s deadline, waited with
  `concurrent.futures.wait`, then `shutdown(wait=False, cancel_futures=True)`.
  Late results are discarded; cache writes happen in the request thread. A
  failure, timeout or uncovered slot makes only that city unavailable (stats,
  verdict and `updated_at` null, `next_open` kept) and is logged once. A
  malformed `courts.json` still raises.

## API

`GET /api/courts?state=&day=&time=&lights=1&parking=1` and
`GET /api/conditions`, slashless, GET only (405 otherwise), never cached.
Shapes are exactly the brief's. At `RALLY_NOW=2026-11-17T17:40:00-07:00`,
`/api/conditions` gives Northridge Park 18:00−07:00, Ocean Park 17:00−08:00
and Pier A Park 20:30−05:00 as the next open slots.

## Published contracts

```text
Verdict = Literal["playable", "breezy", "not_today"]
@dataclass NextOpen: court_id: str; court_name: str; time: str  # ISO with offset
@dataclass ConditionsEntry: city: str; state: str; available: bool; next_open: NextOpen | None
    temp_f, wind_mph, rain_pct: int | None; verdict: Verdict | None
    updated_at: str | None; time_zone: str; checked_at: str  # ISO with offset
get_conditions(instant: datetime) -> list[ConditionsEntry]  # CO, CA, NJ
@dataclass Slot: hhmm: str; at: datetime
@dataclass CourtRow: id, name, city, state, time_zone: str; courts: int; lights, parking, closed: bool
    status_text: str; closed_reason: str | None; slots: list[Slot]
query_courts(filters: Filters, instant: datetime) -> CourtQuery  # .rows, .count
courts_api(filters: Filters, instant: datetime) -> list[dict]
parse_filters(params: QueryDict | dict) -> Filters
```

Differences from the ticket text, following the merged Foundation code:
`pages.formatting.hour(instant, tz)` and `weekday(instant, tz)` take an aware
instant and a zone (not a date or `HH:MM`), and `get_forecast` stamps
`fetched_at` with the request's clock instant rather than a second clock read.
`get_conditions` never raises for weather or cache failures, but does raise
`ImproperlyConfigured` for a malformed court file.

## Configuration

`rally/settings.py` adds `CACHES` (LocMemCache, `LOCATION="rally"`,
`TIMEOUT=600`). LocMemCache is per process; a multi-process deployment swaps
only this setting for a shared backend. `WEATHER_URL` and `RALLY_NOW` are
unchanged. No models or migrations.

## Key files

- `data/courts.json`
- `pages/zoned.py`, `pages/schedule.py`, `pages/filters.py`, `pages/verdict.py`
- `pages/courts.py`, `pages/checks.py` (`pages.E002`)
- `pages/weather.py`, `pages/conditions.py`
- `pages/api.py`, `rally/urls.py`, `rally/settings.py`

## Usage and validation

```bash
uv run python manage.py check
RALLY_NOW=2026-11-17T17:40:00-07:00 uv run python manage.py runserver
curl 'http://localhost:8000/api/courts?state=CA'
curl 'http://localhost:8000/api/conditions'
uv run pytest
```
