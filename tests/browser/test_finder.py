"""Court finder over real HTTP: rows from a URL, the comp values, and JS-off submits.

Each test runs the app on pytest-django's ``live_server`` with ``RALLY_NOW``
at the comp clock (Tuesday 17 Nov 2026, 17:40 in Denver) and ``WEATHER_URL``
pointed at a local ``WeatherStub`` (``ok``), then requests pages over HTTP
with ``urllib``. No outside service is contacted.

These are the JS-off halves of the finder's browser cases. The JS-on
behavior (replaceState, in-place swaps, races, back-forward restore) is
covered by the Node-run script tests in ``tests/unit/test_finder.py``; see
``.bridge/epic-workarounds/RDJ-5.md`` for the Playwright cases still owed.
"""

import re
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

import pytest
from django.core.cache import cache

from pages import courts
from tests.weather_stub import WeatherStub

COMP_NOW = "2026-11-17T17:40:00-07:00"
EMPTY_URL = "/?state=NJ&day=today&time=am&lights=1&parking=1"


@pytest.fixture(scope="session")
def django_db_modify_db_settings(django_db_modify_db_settings_parallel_suffix):
    # live_server needs the test database; its git-ignored directory
    # (settings DATABASES TEST NAME) may not exist in a fresh checkout.
    from django.conf import settings

    Path(settings.DATABASES["default"]["TEST"]["NAME"]).parent.mkdir(parents=True, exist_ok=True)


@pytest.fixture
def site(settings, live_server):
    settings.RALLY_NOW = COMP_NOW
    cache.clear()
    courts._load_court_data.cache_clear()
    weather = WeatherStub("ok").start()
    settings.WEATHER_URL = weather.url
    yield live_server
    weather.stop()
    cache.clear()


def fetch(site, path):
    with urllib.request.urlopen(site.url + path, timeout=10) as response:  # noqa: S310 (local live_server)
        assert response.status == 200
        return response.read().decode("utf-8")


def section(html):
    start = html.index('<section id="courts"')
    return html[start : html.index("</section>", start)]


class _Page(HTMLParser):
    """Collect finder rows, controls and links from the #courts section."""

    def __init__(self):
        super().__init__()
        self.rows = []
        self.inputs = []
        self.links = []
        self.count = ""
        self.empty = False
        self.noscript_submit = False
        self._field = None
        self._row = None
        self._in_noscript = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "li" and "court-row" in classes:
            self._row = {
                "id": attrs["data-court-id"],
                "closed": "court-row--closed" in classes,
                "name": "", "meta": "", "status": "", "badge": "", "chips": [],
            }  # fmt: skip
            self.rows.append(self._row)
        elif tag == "input":
            self.inputs.append(attrs)
        elif tag == "a":
            self.links.append(attrs.get("href"))
        elif tag == "noscript":
            self._in_noscript = True
        elif tag == "button" and self._in_noscript and attrs.get("type") == "submit":
            self.noscript_submit = True
        if "finder__empty" in classes:
            self.empty = True
        field = {
            "court-row__name": "name", "court-row__meta": "meta", "court-row__status": "status",
            "badge": "badge", "chip": "chips", "finder__count": "count",
        }  # fmt: skip
        for cls in classes:
            if cls in field:
                self._field = field[cls]

    def handle_endtag(self, tag):
        if tag in ("h3", "p", "span", "li") and self._field:
            self._field = None
        if tag == "noscript":
            self._in_noscript = False

    def handle_data(self, data):
        if not self._field or not data.strip():
            return
        if self._field == "count":
            self.count += data.strip()
        elif self._field == "chips":
            self._row["chips"].append(data.strip())
        else:
            self._row[self._field] += data.strip()


def page(site, path):
    parser = _Page()
    parser.feed(section(fetch(site, path)))
    return parser


def checked(parsed):
    return {(i["name"], i["value"]) for i in parsed.inputs if "checked" in i}


def summary(parsed):
    return [(r["id"], r["status"], r["badge"], r["chips"], r["closed"]) for r in parsed.rows]


def test_finder_from_a_url(site):
    # Comp 10: /?state=CO&day=tomorrow
    parsed = page(site, "/?state=CO&day=tomorrow")
    assert parsed.count == "2 courts open tomorrow"
    assert [(r["name"], r["chips"]) for r in parsed.rows] == [
        ("Northridge Park", ["7:30 am", "5:00 pm"]),
        ("Redstone Park", ["8:00 am", "10:30 am", "3:00 pm"]),
    ]
    assert [r["badge"] for r in parsed.rows] == ["2 open", "3 open"]
    assert {("state", "CO"), ("day", "tomorrow"), ("time", "any")} == checked(parsed)
    assert "/#courts" in parsed.links
    assert not parsed.empty


def test_comp_08_default_rows(site):
    parsed = page(site, "/")
    assert parsed.count == "4 courts open today"
    assert [(r["name"], r["meta"]) for r in parsed.rows] == [
        ("Northridge Park", "Highlands Ranch, CO · 4 courts · lights · free parking"),
        ("Ocean Park", "Santa Monica, CA · 2 courts · lights"),
        ("Memorial Park", "Santa Monica, CA · 6 courts · lights · free parking"),
        ("Pier A Park", "Hoboken, NJ · 3 courts · lights"),
        ("Church Square Park", "Hoboken, NJ · 2 courts"),
    ]
    assert summary(parsed) == [
        ("northridge-park", "Open until 10 pm", "2 open", ["6:00 pm", "8:30 pm"], False),
        ("ocean-park", "Open until 10 pm", "2 open", ["5:00 pm", "7:30 pm"], False),
        ("memorial-park", "Open until 10 pm", "1 open", ["6:00 pm"], False),
        ("pier-a-park", "Open until 10 pm", "1 open", ["8:30 pm"], False),
        ("church-square-park", "Closed now · opens 7 am", "Closed", [], True),
    ]
    assert "redstone-park" not in [r["id"] for r in parsed.rows]
    assert parsed.links.count("/#courts") == 1
    assert not parsed.empty


def test_comp_09_saturday_closure(site):
    parsed = page(site, "/?day=sat")
    assert parsed.count == "5 courts open on Saturday"
    memorial = next(r for r in parsed.rows if r["id"] == "memorial-park")
    assert memorial["closed"] is True
    assert memorial["status"] == "Closed Saturday for resurfacing"
    assert memorial["badge"] == "Closed"
    assert memorial["chips"] == []
    others = [r for r in parsed.rows if r["id"] != "memorial-park"]
    assert len(others) == 5
    assert all(not r["closed"] and r["chips"] for r in others)


def test_comp_11_empty_state_and_clear_links(site):
    parsed = page(site, EMPTY_URL)
    assert checked(parsed) == {
        ("state", "NJ"), ("day", "today"), ("time", "am"), ("lights", "1"), ("parking", "1"),
    }  # fmt: skip
    assert parsed.count == "No courts open today"
    html = section(fetch(site, EMPTY_URL))
    assert "Times are local to each court." in html
    assert parsed.rows == []
    assert parsed.empty
    assert parsed.links.count("/#courts") == 2
    # Both links go to /#courts; the server renders the default results there.
    cleared = page(site, urllib.parse.urlsplit("/#courts").path)
    assert cleared.count == "4 courts open today"
    assert summary(cleared) == summary(page(site, "/"))


@pytest.mark.parametrize(
    "fields",
    [
        {"state": "CO", "day": "tomorrow", "time": "any"},
        {"state": "all", "day": "sat", "time": "any"},
        {"state": "NJ", "day": "today", "time": "am", "lights": "1", "parking": "1"},
        {"state": "CA", "day": "today", "time": "eve", "lights": "1"},
    ],
)
def test_no_js_submit_matches_the_js_fragment(site, fields):
    # With JS off "Show courts" submits the GET form to "/"; with JS on the
    # script fetches /finder/ with the same serialized fields.
    default = page(site, "/")
    assert default.noscript_submit
    query = urllib.parse.urlencode(fields)
    submitted = page(site, "/?" + query)
    fragment = _Page()
    fragment.feed(fetch(site, "/finder/?" + query))
    assert summary(submitted) == summary(fragment)
    assert submitted.count == fragment.count
    assert checked(submitted) == set(fields.items())


def test_no_js_reload_and_new_request_render_identical_rows(site):
    for path in ("/", "/?day=sat", "/?state=CO&day=tomorrow", EMPTY_URL):
        assert section(fetch(site, path)) == section(fetch(site, path)), path


def test_invalid_values_fall_back_to_the_defaults(site):
    friday = page(site, "/?day=friday&state=TX&time=noon&lights=yes")
    assert summary(friday) == summary(page(site, "/"))
    assert checked(friday) == {("state", "all"), ("day", "today"), ("time", "any")}


def test_fragment_route_serves_the_results_partial(site):
    html = fetch(site, "/finder/?state=CO&day=tomorrow")
    assert re.match(r"\s*<div class=\"finder__results\" data-finder-results", html)
    assert "2 courts open tomorrow" in html
    assert "<form" not in html
