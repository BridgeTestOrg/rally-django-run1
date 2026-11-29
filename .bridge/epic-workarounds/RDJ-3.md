# RDJ-3 workaround record

## Requirement that could not be met as written

RDJ-3 says to extend **ticket 1's** weather stub (`tests/weather_stub.py`,
`WeatherStub.SCENARIOS`) and to write the route tests in
`tests/browser/test_api.py` "using the harness from ticket 1 and
`page.request` against `live_server`", with each test choosing its scenario
through ticket 1's `@pytest.mark.weather(...)` marker and `stub` fixture in
`tests/browser/conftest.py` ("no conftest edit").

That harness does not exist on the base branch `epic/RDJ-1`
(merge-base `eb03b2f99265ded992a89352697c816450636494`): there is no
`tests/` directory, no `tests/browser/conftest.py`, and no Playwright or
pytest-playwright dependency. `docs/RDJ-2-foundation.md` lists the
browser-test harness, the weather stub and the extra test dependencies as
open items of RDJ-2. The essential behavior of RDJ-3 (the data layer and both
JSON routes) does not depend on it, so this is a minor gap.

## Guarded substitute delivered

- `tests/weather_stub.py` is a new, self-contained `WeatherStub` with all five
  scenarios (`ok`, `weather-slow`, `weather-timeout`, `weather-fail-one`,
  `weather-fail-all`) in `WeatherStub.SCENARIOS`, the nearest-court city
  mapping, 192 one-hour periods from 2026-11-16T00:00 local at each city's
  standard offset, the comp 04 values, and `.hits` as
  `{"points", "hourly", "user_agent"}` per city. It adds a `requests` log
  used by the unit tests.
- `tests/browser/test_api.py` runs the AC-2/3/4 route checks over real HTTP
  against pytest-django's `live_server` with `urllib`, not Playwright's
  `page.request`. It picks the scenario with `@pytest.mark.weather(...)`
  through a module-local `stub` fixture (no `tests/browser/conftest.py` is
  created). The `weather` marker is registered in `pytest.ini`.
  The module also overrides `django_db_modify_db_settings` to create the
  git-ignored `test-results/` directory, which `live_server`'s test database
  needs and nothing else creates.
- Unsafe methods over real HTTP are refused by the CSRF middleware (403)
  before `require_GET` answers; the exact 405 is asserted with the Django
  test client.

## Step a human must still take

When ticket 1's browser harness lands (pytest-playwright, `tests/browser/conftest.py`
with the `weather` marker and `stub` fixture), reconcile it with these files:
keep or merge `tests/weather_stub.py` so its `SCENARIOS` validate in that
conftest, remove the module-local `scenario`/`stub` fixtures and the
`django_db_modify_db_settings` override from `tests/browser/test_api.py` if the
harness provides them, and optionally switch the route calls to `page.request`.
AC-7's "ticket 1's browser tests unchanged" cannot be checked until those tests
exist. Do this before or with the epic's integration pull request.
