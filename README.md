# Rally

Django 6.1 app, managed with uv. One page at `/` showing which public outdoor
pickleball courts are open and playable in Highlands Ranch, Santa Monica and
Hoboken.

## Requirements

Python 3.13 (see `.python-version`) and [uv](https://docs.astral.sh/uv/).

## Run

```bash
uv sync
uv run python manage.py migrate
uv run python manage.py runserver     # http://localhost:8000
```

## Settings

Read once, from the environment, in `rally/settings.py`. App code reads
`django.conf.settings`, never the environment.

| Setting | Default | What it does |
|---|---|---|
| `WEATHER_URL` | `https://api.weather.gov` | The National Weather Service base URL. A trailing `/` is stripped. |
| `RALLY_NOW` | unset | An ISO time with an explicit offset (`Z` or `±HH:MM`) that replaces the clock everywhere, for example `RALLY_NOW=2026-11-17T17:40:00-07:00`. A value without an offset, or one that does not parse, makes `manage.py check` fail. |
| `DATABASE_PATH` | `data/rally.db` | The SQLite file, resolved against the project root when relative. Its directory is created if missing; the file is git-ignored. |

The Foundation sends no weather requests and no email. Its Live, Court finder
and Waitlist sections are heading-only shells that later changes fill in.

## Test

```bash
uv run pytest
```

Tests use their own database at `test-results/test_rally.db`, never
`data/rally.db`.
