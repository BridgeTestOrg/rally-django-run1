# RDJ-2: Rally Foundation

## What changed

The Django starter page at `/` is replaced by the Rally page frame:

- the header, the hero (a CSS court drawing with a time-zone "Near you" card),
  How it works, the FAQ and the footer;
- heading-only shells for the Live (`#live`), Court finder (`#courts`) and
  Waitlist (`#waitlist`) sections, so the nav links and hero buttons always land;
- the shared building blocks later tickets use: the content loader, the single
  clock, court-local formatting, settings, the section seam and shared template
  partials.

## Why

This is the epic's first change. Later tickets (Courts & weather, Live, Finder,
Waitlist) each fill in their own files without editing shared ones, so the
seams and conventions land here first.

## How it works

- **Content.** `content/rally.json` (a byte-for-byte copy of the brief) holds
  every visible string. `pages.content.get_content()` loads and validates it
  once per process; the `pages.context_processors.rally` context processor
  exposes it as `content` in every template. `fill(template, values)` and the
  `{% fill %}` tag (in `pages/templatetags/rally.py`) replace `{name}`
  placeholders in one pass, leaving unknown ones intact.
- **Clock.** `pages.clock.now()` is the only clock read in the app. It returns
  `settings.RALLY_NOW` (parsed on every call; it must carry `Z` or `±HH:MM`)
  or `django.utils.timezone.now()`. An invalid value raises
  `ImproperlyConfigured`, and the `pages.E001` system check (registered in
  `PagesConfig.ready()`) makes `manage.py check` fail.
- **Formatting.** `pages.formatting.time`, `hour`, `date` and `weekday` take an
  aware datetime and an IANA zone name and compose "6:00 pm", "10 pm",
  "2 Nov" and "Saturday" from numbers, so output never depends on the process
  time zone or locale.
- **View and sections.** `pages.views.home` (`never_cache`, GET/HEAD/POST only)
  renders `pages/home.html` with `live`, `finder` and `waitlist` contexts from
  `pages/sections/{live,finder,waitlist}.py`. Each section module also owns a
  `urlpatterns` list included at the root by `rally/urls.py`. A POST to `/`
  re-renders the whole page; the owning section processes it.
- **Templates.** `pages/base.html` holds the document head (title and
  description from content, two font preloads, `rally.css`). `pages/home.html`
  renders the page in comp order with inline `partialdef` blocks.
  `pages/components.html` holds the copy-free partials `section_heading`,
  `badge`, `button` and `segmented`, used as
  `{% include "pages/components.html#badge" with label=... variant=... %}`.
- **Hero card.** The server always renders `hero.card.default` and emits
  `hero.card` as `json_script` (`hero-card-data`). `pages/static/pages/hero.js`
  swaps in the `byTimeZone` entry for America/Denver, America/Los_Angeles or
  America/New_York using `textContent` only; anything else, or JS off, keeps
  the default. The card has a fixed height per layout, so the swap never shifts
  the page, and it is a sibling of the labelled `role="img"` court drawing so
  its text stays exposed to assistive technology.
- **Styles and fonts.** `pages/static/pages/rally.css` defines tokens for every
  `styles.md` color, the radii and both font families, the 1160px container,
  responsive rules at 768px, 520px and 360px (inclusive `max-width`), the
  `3px solid #2563EB` / `2px` focus ring (with a light halo on court-green
  bands) and a reduced-motion guard. Bricolage Grotesque and Inter are
  self-hosted as variable WOFF2 files with their `OFL.txt` under
  `pages/static/pages/fonts/`.

## Configuration

Read once in `rally/settings.py`:

| Setting | Default | Notes |
|---|---|---|
| `WEATHER_URL` | `https://api.weather.gov` | Trailing `/` stripped. Not used yet by this change. |
| `RALLY_NOW` | unset | Kept raw; parsed by `pages.clock.now()`. |
| `DATABASE_PATH` | `data/rally.db` | Resolved against `BASE_DIR`; parent directory created. |

The database uses SQLite with `transaction_mode: IMMEDIATE`, a 5 s timeout and
WAL journal mode; tests use `test-results/test_rally.db`. `ALLOWED_HOSTS` is
limited to localhost addresses and `STATIC_ROOT` is `staticfiles/`. No models
or migrations are added.

## Key files

- `rally/settings.py`, `rally/urls.py`
- `pages/clock.py`, `pages/checks.py`, `pages/apps.py`, `pages/formatting.py`
- `pages/content.py`, `pages/context_processors.py`, `pages/templatetags/rally.py`
- `pages/views.py`, `pages/sections/`
- `pages/templates/pages/{base,home,components}.html`, `pages/templates/pages/sections/`
- `pages/static/pages/{rally.css,hero.js,img/logo.svg,fonts/}`
- `content/rally.json`

## Usage and validation

```bash
uv run python manage.py check
RALLY_NOW=2026-11-17T17:40 uv run python manage.py check   # fails: no offset
uv run python manage.py runserver
uv run pytest
```

## Not in this change

The browser-test harness (pytest-playwright, the weather stub, console-error
fixtures), the browser page, cross-cutting and form-contract tests, the extra
test dependencies and the CI browser steps are outside this implementation
plan; they are listed as open items for this ticket.
