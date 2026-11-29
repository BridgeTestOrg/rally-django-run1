# RDJ-6: Waitlist

## What changed

The heading-only `#waitlist` shell from RDJ-2 is replaced by the working
"Get on the court list" waitlist (comps 13–17):

- a `WaitlistSignup` model stored in the SQLite table `waitlist`, created by
  the migration `pages/migrations/0001_waitlist.py`;
- an idempotent `join()` that stores each email once, even for simultaneous
  requests;
- a server-validated Django form with error, duplicate and success states,
  posted to `/` as a plain form that works with JavaScript off;
- a small deferred script that submits in place, shows "Joining…" and ignores
  a second press.

## Why

The hero's "Join the waitlist" buttons landed on a heading with no form. This
is the last feature on the page's critical path.

## How it works

- **Model** (`pages/models.py`). `email` is `EmailField(max_length=254,
  unique=True)`; `city` and `level` are `CharField`s with `CheckConstraint`
  allow-lists (`highlands-ranch`, `santa-monica`, `hoboken` and `new`, `mid`,
  `pro`); `created_at` has no `auto_now_add`, so it always comes from
  `pages.clock.now()` and honours `RALLY_NOW`. The `city` column has the index
  `waitlist_city`.
- **Domain** (`pages/waitlist.py`). `WaitlistForm` takes every error message
  from `content.waitlist.errors`. `join(email, city, level, instant)` lower-cases
  and strips the email. Inside one `transaction.atomic()` block (which opens an
  `IMMEDIATE` transaction holding SQLite's write lock) it inserts first in a
  nested savepoint, with no read before the write. On success it counts the
  city's rows in the same transaction and returns `Joined(city, place)`. On an
  email `IntegrityError` it reads the stored row and returns
  `Duplicate(city, created_at)`; the row is never changed. Any other integrity
  failure is re-raised. The module never reads the clock.
- **Section** (`pages/sections/waitlist.py`). GET and HEAD give the idle form
  (Highlands Ranch and "New to it" selected). A POST binds the form: invalid
  input gives `state="error"` with the bound values; valid input calls
  `join(..., now())` and gives `joined` (place, city label) or `duplicate`
  (the **stored** city's label and its join date, formatted in that city's
  time zone, for example "17 Nov"). A `DatabaseError` gives the error state
  with `content.waitlist.errors.server`, and logs only
  `waitlist join failed (<exception class>)`.
- **Template** (`pages/templates/pages/sections/waitlist.html`). The form is
  `method="post" action="/#waitlist" novalidate` with a CSRF token, so the
  server is the only validator. Each error sits under its field with a stable
  id, linked by `aria-describedby`, and the field has `aria-invalid="true"`.
  On the error path, a missing or unknown city adds a selected empty option
  labelled with `fields.city`. `#waitlist-panel` (`aria-live="polite"`) holds
  a replaceable `[data-waitlist-content]` card and a visually hidden
  `role="status"` node that is mounted from the first render. All copy comes
  from `content.waitlist` and is auto-escaped.
- **Script** (`pages/static/pages/waitlist/waitlist.js`). One delegated
  `submit` listener on the panel. It posts `new FormData(form)`, which carries
  the CSRF token, to `/`, parses the returned page and swaps only the card.
  Focus moves only if it was inside the panel: to the first invalid field, or
  to the result heading. A network failure falls back to the native post; a
  bad response keeps the form and shows the content-backed retry message.
- **Styles** (`pages/static/pages/waitlist/waitlist.css`). Section-scoped. At
  1280px the 585px card starts at x=611; the columns stack at 768px and below.
  Controls are at least 44px tall and the button is 48px.

## Configuration and database

- New table `waitlist` at `DATABASE_PATH`, created only by
  `uv run python manage.py migrate` (already listed in `README.md` before
  `runserver`). The app never creates tables at request time.
- No new settings and no new dependencies. No email is sent.
- **Deployment prerequisite:** before real addresses are collected, the
  deployment owner must turn off `DEBUG` and any SQL-parameter or request-body
  logging.

## Key files

- `pages/models.py`, `pages/migrations/0001_waitlist.py`
- `pages/waitlist.py`, `pages/sections/waitlist.py`
- `pages/templates/pages/sections/waitlist.html`
- `pages/static/pages/waitlist/waitlist.css`, `pages/static/pages/waitlist/waitlist.js`
- `tests/unit/test_waitlist.py`, `tests/browser/test_waitlist.py`

## Usage and validation

```bash
DATABASE_PATH=$(mktemp -d)/rally.db uv run python manage.py migrate
uv run python manage.py makemigrations --check --dry-run
uv run pytest tests/unit/test_waitlist.py
uv run pytest tests/browser/test_waitlist.py   # skipped unless Playwright is installed
```
