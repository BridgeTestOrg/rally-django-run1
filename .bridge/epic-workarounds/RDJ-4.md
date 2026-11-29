# RDJ-4 workaround and hand-off record

## 1. Browser tests (`tests/browser/test_live.py`): planned hand-off

**Requirement.** RDJ-4 Requirement 11 and AC-1, AC-2, AC-3 (browser half) and
AC-4 ask for `tests/browser/test_live.py` on "the harness from ticket 1":
pytest-playwright, `tests/browser/conftest.py` with the `weather` marker, the
cold-cache `stub` fixture, and the console-error `page` / `new_page` fixtures.

**Why it could not be met unattended.** That harness is not on the base
branch `epic/RDJ-1`: there is no `tests/browser/conftest.py` and no Playwright
dependency. The same gap is recorded in `.bridge/epic-workarounds/RDJ-3.md`.
Adding the dependency means editing `pyproject.toml` / `uv.lock`, which this
ticket's scope boundary forbids. The implementation plan (step 9.6) also says
not to add browser tests and to report them as gaps. The Live section itself
works without them: this is a verification gap, not a missing feature.

**Substitute delivered (not the original requirement).**

- `tests/unit/test_live.py` (37 tests, passing under `TZ=UTC` and
  `TZ=America/New_York`). It drives the fragment through the Django test client,
  both with `get_conditions` patched and through the real conditions service
  with `tests/weather_stub.py` scenarios `ok`, `weather-fail-one` and
  `weather-fail-all`. It covers the comp 04 values and "updated just now", the
  one-city and all-city failure states, the raised-exception notice (200), and
  GET-only, no-cache behaviour. It also checks that `/` never reads the clock,
  the weather or the database.
- A one-off rendered review (plan step 8), done outside the repository with
  local headless Chrome over the DevTools protocol against `runserver` and the
  same stub scenarios, at 1280px, 390px and 320px. Measured: cards
  360×230 at x=84/460/836 (desktop) and 358×230 at x=16 with 16px gaps (phone);
  skeleton and card heights equal; CLS 0 for the `weather-slow` swap;
  `aria-busy` true → false; status text "Loading live conditions…" outside the
  busy region; shimmer `1.4s`, `none` under reduced motion; no horizontal
  overflow at 320px; zero console messages in the four scenarios; the client
  fallback (network error, HTTP 500, missing nodes, 5 s timeout) shows the
  template notice. These are observations, not committed automated tests.

**Human step still owed** (before or with the epic's integration pull
request, once ticket 1's browser harness lands): write
`tests/browser/test_live.py` on that harness as Requirement 11 describes
(`ok`, `weather-slow` with the layout-shift observer, `weather-fail-one`,
`weather-fail-all`, screenshots to `test-results/screens/`), then run
`uv run pytest tests/browser/test_live.py`. AC-1, AC-2, AC-4 and the browser
half of AC-3 are **not verified by an automated browser test** until then.

## 2. AC-6 screenshots attached to the pull request: planned hand-off

**Requirement.** AC-6: "the saved screenshots side by side with the comps,
attached to the PR".

**Status.** The comparison was made (plan step 8, rubric in the run record),
but the screenshots live in the worker's temporary directory. This worker has
no way to attach images to a GitHub pull request.

**Human step still owed** (during PR review): regenerate the live-region
screenshots per scenario and viewport (by the browser tests above, or by hand
at `RALLY_NOW=2026-11-17T17:40:00-07:00` with `WEATHER_URL` pointed at
`tests/weather_stub.py`) and attach them next to comps 04–07.

## 3. Not a workaround: open conflict that needs a human decision

`tests/unit/test_guards.py::test_only_api_views_read_the_clock` (ticket 2)
allows only `pages/api.py` and `pages/checks.py` to import `pages.clock`.
RDJ-4 Requirement 2 requires the fragment view in `pages/sections/live.py` to
call `now()` from `pages/clock.py`. The scope boundary forbids editing ticket
2's modules, and AC-8 requires the diff to stay inside the five listed paths.
No workaround was applied: the guard was not edited, and the import was not
disguised. The test fails on this branch and passes on the base. A human must
decide whether to add `pages/sections/live.py` to that guard's allow-list.
Sibling section tickets will meet the same guard.

## 4. Other scope notes

- The plan's implementation record `docs/RDJ-4-*.md` was not written because
  the scope boundary excludes it. This file is required by the epic run
  itself and is the one path outside the scope boundary.
- `content/rally.json`'s "We'll try again in a minute" contradicts the
  approved single-request behaviour. It was left unchanged for the content
  owner.
