# RDJ-6 workaround and verification hand-off record

All of the waitlist's runtime behavior is implemented. Nothing here is a missing
feature. These are checks this unattended run could not perform the way the
ticket names them, the substitute evidence it produced instead, and the step a
human still owes.

## 1. Browser test suite not run under pytest-playwright (planned hand-off)

- **Requirement.** AC-1, AC-4 (bad-email browser test), AC-5, AC-6 (JS-off half)
  and AC-8 name `uv run pytest tests/browser/test_waitlist.py -k ...`.
- **Why it could not run.** The repository has no pytest-playwright dependency
  and no browser harness. RDJ-2 lists the harness under "Not in this change"
  (`docs/RDJ-2-foundation.md`), and `pyproject.toml` / conftest files are outside
  this ticket's scope.
  `uv run pytest tests/browser/test_waitlist.py -rs` →
  `SKIPPED: pytest-playwright is not installed`. The corrected rerun
  `uv run --offline --with pytest-playwright pytest tests/browser/test_waitlist.py`
  → `pytest-playwright was not found in the cache` (no network).
- **Guarded substitute delivered.** `tests/browser/test_waitlist.py` is written
  in full: bad email, success and duplicate, joining and double press, reduced
  motion, no-JS native post, control sizes and overflow, measured boxes and
  screenshots. It calls `pytest.importorskip("playwright.sync_api")`, so it
  skips only when Playwright is absent and runs as soon as the harness lands.
  The same behaviors were also checked live at head `8ec69f0` with the
  installed Google Chrome driven headless over the DevTools protocol (a scratch
  script, not committed), against `manage.py runserver` with
  `RALLY_NOW=2026-11-17T17:40:00-07:00` and a disposable `DATABASE_PATH`:
  58/58 checks passed. Those checks covered card x=611 / w=585 / top 72 and
  lead x=84 at 1280px; controls ≥44px and button 48px; no sideways scroll and
  unbroken level labels at 320, 360, 520, 768, 1024 and 1280px; the bad-email
  error, kept value, `aria-describedby` and #B42318; success "You're #N for
  Highlands Ranch, CO." with "Browse courts" → `#courts`; duplicate with the
  stored city and "17 Nov"; joining (disabled, "Joining…" on the button and in
  the status node, second click and `requestSubmit()` sent no request, one row
  per email in SQLite); the spinner `animation-name: none` under reduced motion;
  JS-off native post success and error; and no console errors in the waitlist
  flows. That substitute is evidence only, not the ticket's named command.
- **Human step.** When the browser harness (pytest-playwright plus Chromium and
  the CI browser step) is added, run
  `uv run pytest tests/browser/test_waitlist.py` and confirm it passes.

## 2. RDJ-2 cross-cutting, axe and keyboard tests do not exist (target absent)

- **Requirement.** AC-6 names `tests/browser/test_cross_cutting.py -k form_contract`.
  AC-8 names "ticket 1's axe scan and keyboard walk".
- **Observation.** Neither file nor test exists at the base `eb03b2f`; RDJ-2 did
  not ship them. This ticket may not create them.
- **Human step.** Once those tests exist, run them with the waitlist form
  rendered.

## 3. Screenshots attached to the PR (AC-9)

- Screenshots of comps 13–17 and the comp 01 region at 1280px and 390px were
  taken from the live render and reviewed side by side with the comps. They are
  saved locally to `test-results/screens/` (git-ignored). This run cannot upload
  images to a GitHub PR.
- **Human step.** Attach the screenshots (or the browser suite's output in
  `test-results/screens/`) to the PR.

## 4. Pre-existing console 404 for /favicon.ico (not this ticket)

- On a fresh browser profile's first load, Chrome logs a 404 for `/favicon.ico`.
  The page declares no icon in `pages/templates/pages/base.html` (RDJ-2's file,
  read-only here, and unchanged since `eb03b2f`). The waitlist flows themselves
  logged no console errors.
- **Human step.** Decide whether the Foundation should declare an icon.

## 5. Deployment prerequisite (owner action before real collection)

Before real addresses are collected, the deployment owner must turn off
`DEBUG` and any SQL-parameter or request-body logging. `rally/settings.py` is
read-only for this ticket and was not changed.

## Files outside the ticket's edit list (disclosed)

- `docs/RDJ-6-waitlist.md`: the implementation record the plan requires.
- `pages/tests.py`: `test_section_shells_are_heading_only[waitlist-waitlist]`
  was updated, not deleted. It still asserts the eyebrow, the heading and
  `aria-labelledby`, but skips the "no form" check for the waitlist only,
  because this ticket replaces that shell.
- `tests/__init__.py`, `tests/unit/__init__.py`, `tests/browser/__init__.py`:
  empty package markers. Without them the two `test_waitlist.py` modules collide
  under pytest's default import mode, and `pytest.ini` is read-only.
