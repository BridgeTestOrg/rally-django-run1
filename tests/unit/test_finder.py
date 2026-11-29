"""Court finder: presentation, routes and the finder script's behavior.

Presentation tests use in-memory ``CourtRow`` fixtures and a fixed instant
(never ``data/courts.json`` or the system clock) by replacing the finder's
``query_courts`` boundary. Route tests use the Django test client. The script
tests run ``pages/static/pages/finder/finder.js`` under Node with small DOM,
fetch, history and timer doubles; no browser or extra tooling is involved.
"""

import json
import shutil
import subprocess
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
from django.template.loader import render_to_string
from django.test import RequestFactory

from pages.content import get_content
from pages.courts import CourtQuery, CourtRow
from pages.filters import Filters
from pages.schedule import Slot
from pages.sections import finder

INSTANT = datetime(2026, 11, 17, 17, 40, tzinfo=ZoneInfo("America/Denver"))
DENVER = "America/Denver"
LA = "America/Los_Angeles"
EMPTY_FILTERS = "/?state=NJ&day=today&time=am&lights=1&parking=1"


def slot(hhmm, tz, day="2026-11-17"):
    hour, minute = (int(part) for part in hhmm.split(":"))
    year, month, dom = (int(part) for part in day.split("-"))
    return Slot(hhmm=hhmm, at=datetime(year, month, dom, hour, minute, tzinfo=ZoneInfo(tz)))


def court_row(
    court_id="a-park",
    name="A Park",
    *,
    city="Highlands Ranch",
    state="CO",
    tz=DENVER,
    courts=4,
    lights=False,
    parking=False,
    closed=False,
    status="Open until 10 pm",
    reason=None,
    slots=None,
):
    return CourtRow(
        id=court_id,
        name=name,
        city=city,
        state=state,
        time_zone=tz,
        courts=courts,
        lights=lights,
        parking=parking,
        closed=closed,
        status_text=status,
        closed_reason=reason,
        slots=[] if closed else list(slots if slots is not None else [slot("18:00", tz)]),
    )


@pytest.fixture
def fake_query(monkeypatch):
    """Replace the finder's query boundary; record the filters it receives."""
    calls = []

    def install(rows):
        def query(filters, instant):
            calls.append((filters, instant))
            return CourtQuery(rows=list(rows), count=sum(1 for row in rows if not row.closed))

        monkeypatch.setattr(finder, "query_courts", query)
        return calls

    return install


def render_results(results):
    request = RequestFactory().get("/finder/")
    return render_to_string(
        "pages/sections/finder.html#results", {"finder": {"results": results}}, request=request
    )


def live_region(html):
    start = html.index('aria-live="polite"')
    return html[start : html.index("</div>", start)]


# build_results: count line, rows, badges, chips


def test_count_line_one_court_tomorrow(fake_query):
    fake_query([court_row()])
    results = finder.build_results(Filters(day="tomorrow"), INSTANT)
    assert results["count"] == 1
    assert results["count_line"] == "1 court open tomorrow"


def test_count_line_many_courts_today(fake_query):
    fake_query([court_row("a"), court_row("b"), court_row("c")])
    results = finder.build_results(Filters(), INSTANT)
    assert results["count_line"] == "3 courts open today"


def test_closed_rows_only_count_none_and_rows_kept(fake_query):
    closed = court_row("m", "Memorial Park", closed=True, status="Closed Saturday for resurfacing")
    fake_query([closed])
    results = finder.build_results(Filters(day="sat"), INSTANT)
    assert results["count"] == 0
    assert results["count_line"] == "No courts open on Saturday"
    assert [row["id"] for row in results["rows"]] == ["m"]
    html = render_results(results)
    assert "court-row--closed" in html
    assert "finder__empty" not in html
    assert "No courts open on Saturday" in html


def test_rows_keep_query_order_and_status_text(fake_query):
    rows = [
        court_row("z", "Zed Park", status="Status passed through as given"),
        court_row("a", "Alpha Park", closed=True, status="Closed now · opens 7 am"),
        court_row("m", "Mid Park"),
    ]
    fake_query(rows)
    results = finder.build_results(Filters(), INSTANT)
    assert [row["id"] for row in results["rows"]] == ["z", "a", "m"]
    assert results["rows"][0]["status"] == "Status passed through as given"
    assert results["rows"][1]["status"] == "Closed now · opens 7 am"
    assert results["count_line"] == "2 courts open today"


@pytest.mark.parametrize(
    ("lights", "parking", "meta"),
    [
        (True, True, "Highlands Ranch, CO · 4 courts · lights · free parking"),
        (True, False, "Highlands Ranch, CO · 4 courts · lights"),
        (False, True, "Highlands Ranch, CO · 4 courts · free parking"),
        (False, False, "Highlands Ranch, CO · 4 courts"),
    ],
)
def test_meta_with_and_without_amenities(fake_query, lights, parking, meta):
    fake_query([court_row(lights=lights, parking=parking)])
    assert finder.build_results(Filters(), INSTANT)["rows"][0]["meta"] == meta


def test_open_badge_counts_slots_and_closed_badge(fake_query):
    fake_query(
        [
            court_row("o", slots=[slot("18:00", DENVER), slot("20:30", DENVER)]),
            court_row("c", closed=True, status="Closed now · opens 7 am"),
        ]
    )
    open_row, closed_row = finder.build_results(Filters(), INSTANT)["rows"]
    assert (open_row["badge_variant"], open_row["badge_label"]) == ("open", "2 open")
    assert (closed_row["badge_variant"], closed_row["badge_label"]) == ("closed", "Closed")
    assert open_row["chips"] == ["6:00 pm", "8:30 pm"]
    assert closed_row["chips"] == []


def test_closed_row_renders_badge_reason_and_no_chips(fake_query):
    fake_query([court_row("m", "Memorial Park", closed=True, status="Closed Saturday for resurfacing")])
    html = render_results(finder.build_results(Filters(day="sat"), INSTANT))
    row = html[html.index('data-court-id="m"') : html.index("</li>", html.index('data-court-id="m"'))]
    assert "Closed Saturday for resurfacing" in row
    assert 'class="badge badge--closed">Closed<' in row
    assert "court-row__chips" not in row
    assert 'class="chip"' not in row


def test_los_angeles_chip_in_court_time_under_utc(fake_query, process_tz):
    process_tz("UTC")
    # 02:00 UTC on 18 Nov is 6:00 pm on 17 Nov in Los Angeles.
    utc_slot = Slot(hhmm="18:00", at=datetime(2026, 11, 18, 2, 0, tzinfo=UTC))
    fake_query([court_row("ocean-park", city="Santa Monica", state="CA", tz=LA, slots=[utc_slot])])
    results = finder.build_results(Filters(), INSTANT)
    assert results["rows"][0]["chips"] == ["6:00 pm"]
    assert '<li class="chip">6:00 pm</li>' in render_results(results)


def test_filter_key_is_normalized():
    assert finder.filter_key(Filters()) == "state=all&day=today&time=any"
    assert (
        finder.filter_key(Filters(state="NJ", day="sat", time="eve", lights=True, parking=True))
        == "state=NJ&day=sat&time=eve&lights=1&parking=1"
    )
    assert finder.filter_key(Filters(parking=True)) == "state=all&day=today&time=any&parking=1"


# The results partial


def test_results_with_rows_have_clear_link_note_and_polite_count(fake_query):
    fake_query([court_row("a"), court_row("b")])
    html = render_results(finder.build_results(Filters(), INSTANT))
    copy = get_content()["finder"]
    assert html.count('href="/#courts"') == 1
    assert copy["localNote"] in html
    region = live_region(html)
    assert "2 courts open today" in region
    assert copy["localNote"] in region
    assert copy["clear"] not in region
    assert "finder__empty" not in html
    assert html.count('<li class="court-row') == 2


def test_empty_results_show_box_two_clear_links_and_note(fake_query):
    fake_query([])
    html = render_results(finder.build_results(Filters(state="NJ"), INSTANT))
    copy = get_content()["finder"]
    assert "No courts open today" in live_region(html)
    assert copy["emptyTitle"] in html
    assert copy["emptyBody"] in html
    assert copy["localNote"] in html
    assert html.count('href="/#courts"') == 2
    assert html.count(f">{copy['clear']}<") == 2
    assert 'class="button button--court finder__empty-action" href="/#courts"' in html
    assert "<ul" not in html


def test_results_partial_has_the_parts_the_script_swaps(fake_query):
    fake_query([court_row()])
    html = render_results(finder.build_results(Filters(day="sat"), INSTANT))
    assert 'data-finder-results data-finder-key="state=all&amp;day=sat&amp;time=any"' in html
    for marker in ("data-finder-count", "data-finder-body", "data-finder-list"):
        assert html.count(marker) == 1, marker


def test_fixture_text_is_escaped(fake_query):
    fake_query([court_row(name="<script>alert(1)</script>", city="A & B")])
    html = render_results(finder.build_results(Filters(), INSTANT))
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "A &amp; B" in html


# Routes


class _Form(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inputs = []
        self.legends = []
        self.fieldsets = 0
        self.forms = []
        self._legend = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input":
            self.inputs.append(attrs)
        elif tag == "fieldset":
            self.fieldsets += 1
        elif tag == "form":
            self.forms.append(attrs)
        elif tag == "legend":
            self._legend = True
            self.legends.append("")

    def handle_endtag(self, tag):
        if tag == "legend":
            self._legend = False

    def handle_data(self, data):
        if self._legend:
            self.legends[-1] += data


def finder_section(html):
    start = html.index('<section id="courts"')
    return html[start : html.index("</section>", start)]


def parse_form(html):
    parser = _Form()
    parser.feed(finder_section(html))
    return parser


def checked(form):
    return {(i["name"], i["value"]) for i in form.inputs if "checked" in i}


def test_full_page_renders_checked_controls_from_the_url(client):
    response = client.get(EMPTY_FILTERS)
    assert response.status_code == 200
    html = response.content.decode()
    form = parse_form(html)
    assert form.forms == [
        {
            "class": "finder__panel",
            "method": "get",
            "action": "/",
            "aria-label": "Filter courts",
            "autocomplete": "off",
            "data-finder-form": None,
            "data-default-state": "all",
            "data-default-day": "today",
            "data-default-time": "any",
        }
    ]
    assert form.fieldsets == 4
    assert form.legends == ["State", "Day", "Time", "Must have"]
    assert {i["name"] for i in form.inputs} == {"state", "day", "time", "lights", "parking"}
    assert checked(form) == {
        ("state", "NJ"), ("day", "today"), ("time", "am"), ("lights", "1"), ("parking", "1"),
    }  # fmt: skip
    boxes = [i for i in form.inputs if i["type"] == "checkbox"]
    assert [(b["name"], b["value"]) for b in boxes] == [("lights", "1"), ("parking", "1")]
    radios = [i for i in form.inputs if i["type"] == "radio"]
    assert [r["value"] for r in radios] == [
        "all", "CO", "CA", "NJ", "today", "tomorrow", "sat", "any", "am", "pm", "eve",
    ]  # fmt: skip
    section = finder_section(html)
    assert "No courts open today" in section
    assert "<noscript>" in section and "Show courts" in section
    assert 'type="submit"' in section


def test_every_control_has_a_label():
    from django.test import Client

    html = Client().get("/").content.decode()
    form = parse_form(html)
    section = finder_section(html)
    for control in form.inputs:
        assert f'for="{control["id"]}"' in section, control


def test_invalid_day_renders_the_defaults(client):
    friday = client.get("/?day=friday")
    assert friday.status_code == 200
    default = client.get("/")
    assert ("day", "today") in checked(parse_form(friday.content.decode()))
    body = finder_section(friday.content.decode())
    assert body == finder_section(default.content.decode())


def test_normalized_filters_reach_the_query_once(client, fake_query):
    calls = fake_query([court_row()])
    response = client.get("/finder/?state=CO&state=CA&day=tomorrow&time=nope&lights=yes&parking=1")
    assert response.status_code == 200
    assert [filters for filters, _ in calls] == [
        Filters(state="CO", day="tomorrow", time="any", lights=False, parking=True)
    ]
    assert calls[0][1] == datetime.fromisoformat(settings.RALLY_NOW)


def test_each_render_reads_the_clock_once(client, fake_query, monkeypatch):
    fake_query([court_row()])
    reads = []

    def clock():
        reads.append(1)
        return INSTANT

    monkeypatch.setattr(finder, "now", clock)
    client.get("/")
    assert len(reads) == 1
    client.get("/finder/?day=sat")
    assert len(reads) == 2


def test_fragment_route_is_get_only_and_uncached(client):
    response = client.get("/finder/?state=CO&day=tomorrow")
    assert response.status_code == 200
    assert "no-cache" in response["Cache-Control"]
    html = response.content.decode()
    assert html.strip().startswith('<div class="finder__results" data-finder-results')
    assert "<form" not in html and "<section" not in html
    assert "2 courts open tomorrow" in html
    assert client.post("/finder/").status_code == 405
    assert client.put("/finder/").status_code == 405


def test_fragment_and_page_render_the_same_results(client):
    for query in ("", "?day=sat", "?state=CO&day=tomorrow", EMPTY_FILTERS[1:]):
        page = finder_section(client.get("/" + query).content.decode())
        fragment = client.get("/finder/" + query).content.decode().strip()
        assert fragment in page, query


def test_finder_renders_without_contacting_the_weather_service(client, weather_stub):
    stub = weather_stub("ok")
    assert client.get("/?day=sat").status_code == 200
    assert client.get("/finder/?day=sat").status_code == 200
    assert stub.requests == []


# The finder script, run under Node with DOM, fetch, history and timer doubles

SCRIPT = Path(settings.BASE_DIR) / "pages" / "static" / "pages" / "finder" / "finder.js"

HARNESS = r"""
"use strict";
const fs = require("fs");
const vm = require("vm");
const [, , SRC, SCENARIO] = process.argv;

function matches(el, sel) {
  const m = /^([a-z]+)?(?:\[([a-z-]+)(?:="([^"]*)")?\])?$/.exec(sel);
  if (!m) throw new Error("unsupported selector " + sel);
  const [, tag, attr, val] = m;
  if (tag && el.tag !== tag) return false;
  if (attr) {
    const v = attr === "type" && el.tag === "input" ? el.type : el.getAttribute(attr);
    if (v === null || v === undefined) return false;
    if (val !== undefined && v !== val) return false;
  }
  return true;
}

const log = { replace: [], assign: [], fetches: [], console: [], focus: 0, scroll: 0 };

class El {
  constructor(tag, attrs = {}, children = [], text = "") {
    this.tag = tag; this.attrs = { ...attrs }; this.childNodes = children;
    this.textContent = text; this.listeners = {}; this.textLog = [];
  }
  getAttribute(n) { return Object.prototype.hasOwnProperty.call(this.attrs, n) ? this.attrs[n] : null; }
  setAttribute(n, v) { this.attrs[n] = String(v); }
  removeAttribute(n) { delete this.attrs[n]; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  dispatch(t, e = {}) { (this.listeners[t] || []).forEach((f) => f(e)); }
  replaceChildren(...nodes) { this.childNodes = nodes; }
  *walk() { for (const c of this.childNodes) { yield c; yield* c.walk(); } }
  querySelectorAll(sel) { return [...this.walk()].filter((e) => matches(e, sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  focus() { log.focus++; }
  scrollIntoView() { log.scroll++; }
}

class Count extends El {
  get textContent() { return this._text; }
  set textContent(v) { this._text = v; if (this.textLog) this.textLog.push(v); }
}

class Input extends El {
  constructor(name, value, type) { super("input", { name, value, type }); this.name = name; this.value = value; this.type = type; this.checked = false; }
}

const GROUPS = { state: ["all", "CO", "CA", "NJ"], day: ["today", "tomorrow", "sat"], time: ["any", "am", "pm", "eve"] };
let form, results, count, body, document;

function bodyFor(rows) {
  return rows === null ? [new El("div", { "data-empty": "" })] : [new El("ul", { "data-finder-list": "", "data-rows": rows })];
}

function makePage({ search, key, countText = "4 courts open today", rows = "initial", picks = {} }) {
  const inputs = [];
  for (const [name, values] of Object.entries(GROUPS)) {
    for (const value of values) {
      const input = new Input(name, value, "radio");
      input.checked = (picks[name] || values[0]) === value;
      inputs.push(input);
    }
  }
  for (const name of ["lights", "parking"]) {
    const input = new Input(name, "1", "checkbox");
    input.checked = !!picks[name];
    inputs.push(input);
  }
  form = new El("form", { "data-finder-form": "", "data-default-state": "all", "data-default-day": "today", "data-default-time": "any" }, inputs);
  count = new Count("p", { "data-finder-count": "" }, [], countText);
  count.textLog = [];
  const note = new El("p", {}, [], "Times are local to each court.");
  const live = new El("div", { "aria-live": "polite" }, [count, note]);
  const clear = new El("a", { href: "/#courts" });
  body = new El("div", { "data-finder-body": "" }, bodyFor(rows));
  results = new El("div", { "data-finder-results": "", "data-finder-key": key }, [new El("div", {}, [live, clear]), body]);
  document = new El("#document", {}, [form, results]);
  document.createElement = (tag) => {
    if (tag !== "template") throw new Error("unexpected createElement " + tag);
    const t = { content: new El("#fragment") };
    Object.defineProperty(t, "innerHTML", { set(html) { t.content = parseFragment(html); } });
    return t;
  };
  location.search = search;
}

function parseFragment(html) {
  const frag = new El("#fragment");
  const root = /<div data-finder-results data-finder-key="([^"]*)">/.exec(html);
  if (!root) return frag;
  const kids = [];
  const c = /<p data-finder-count>([^<]*)<\/p>/.exec(html);
  if (c) kids.push(new El("p", { "data-finder-count": "" }, [], c[1]));
  const b = /<div data-finder-body>([\s\S]*)<\/div><\/div>$/.exec(html);
  if (b) {
    const list = /<ul data-finder-list data-rows="([^"]*)"><\/ul>/.exec(b[1]);
    kids.push(new El("div", { "data-finder-body": "" }, list ? bodyFor(list[1]) : b[1].includes("data-empty") ? bodyFor(null) : []));
  }
  frag.childNodes = [new El("div", { "data-finder-results": "", "data-finder-key": root[1] }, kids)];
  return frag;
}

function frag(key, text, rows) {
  const inner = rows === null ? "<div data-empty></div>" : `<ul data-finder-list data-rows="${rows}"></ul>`;
  return `<div data-finder-results data-finder-key="${key}"><p data-finder-count>${text}</p><div data-finder-body>${inner}</div></div>`;
}

const location = { search: "", assign(url) { log.assign.push(url); } };
const history = { length: 1, replaceState(state, title, url) { log.replace.push(url); location.search = new URL(url, "http://rally.test").search; } };
let timers = [];
let timerId = 0;
const winListeners = {};

function fetchDouble(url, init) {
  return new Promise((resolve, reject) => {
    const req = { url, init, resolve, reject, ignoreAbort: false };
    init.signal.addEventListener("abort", () => {
      if (!req.ignoreAbort) reject(Object.assign(new Error("aborted"), { name: "AbortError" }));
    });
    log.fetches.push(req);
  });
}

class FormDataDouble {
  constructor(f) { this.pairs = []; for (const i of f.querySelectorAll("input")) if (i.checked) this.pairs.push([i.name, i.value]); }
  get(n) { const p = this.pairs.find((x) => x[0] === n); return p ? p[1] : null; }
  [Symbol.iterator]() { return this.pairs[Symbol.iterator](); }
}

function respond(req, status, text) {
  req.resolve({ ok: status >= 200 && status < 300, status, text: () => Promise.resolve(text) });
}

const tick = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setImmediate(r)); };
const runTimers = () => { const due = timers; timers = []; due.forEach((t) => t.f()); };

function boot() {
  const record = (...args) => log.console.push(args.map(String).join(" "));
  const ctx = {
    document, location, history, fetch: fetchDouble, AbortController, URLSearchParams, FormData: FormDataDouble,
    setTimeout: (f) => { const id = ++timerId; timers.push({ id, f }); return id; },
    clearTimeout: (id) => { timers = timers.filter((t) => t.id !== id); },
    console: { log: record, warn: record, error: record, info: record, debug: record },
    scrollTo: () => log.scroll++, scroll: () => log.scroll++, scrollBy: () => log.scroll++,
    addEventListener: (t, f) => { (winListeners[t] = winListeners[t] || []).push(f); },
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(SRC, "utf8"), ctx);
}

function fire(type, event = {}) { (winListeners[type] || []).forEach((f) => f(event)); }

function pick(name, value) {
  for (const i of form.querySelectorAll("input")) {
    if (i.name !== name) continue;
    if (i.type === "radio") i.checked = i.value === value;
    else i.checked = value === "1";
  }
  form.dispatch("change", {});
}

function snap() {
  const list = results.querySelector("[data-finder-list]");
  return {
    search: location.search,
    key: results.getAttribute("data-finder-key"),
    count: count.textContent,
    countLog: count.textLog.slice(),
    rows: list ? list.getAttribute("data-rows") : null,
    empty: !!results.querySelector("[data-empty]"),
    busy: [...document.walk()].filter((e) => e.getAttribute("aria-busy") === "true").map((e) => e.tag + (e.getAttribute("data-finder-list") !== null ? ":list" : e.getAttribute("data-finder-body") !== null ? ":body" : "")),
    replace: log.replace.slice(),
    assign: log.assign.slice(),
    fetches: log.fetches.map((f) => f.url),
    aborted: log.fetches.map((f) => f.init.signal.aborted),
    pendingTimers: timers.length,
    console: log.console.slice(),
    focus: log.focus,
    scroll: log.scroll,
    sameForm: document.querySelector("[data-finder-form]") === form,
    historyLength: history.length,
    checked: form.querySelectorAll("input").filter((i) => i.checked).map((i) => i.name + "=" + i.value),
  };
}

const DEFAULT_KEY = "state=all&day=today&time=any";
const SAT_KEY = "state=all&day=sat&time=any";
const CO_KEY = "state=CO&day=today&time=any";

const scenarios = {
  async change() {
    makePage({ search: "", key: DEFAULT_KEY }); boot();
    pick("day", "sat");
    const out = { requested: snap() };
    respond(log.fetches[0], 200, frag(SAT_KEY, "5 courts open on Saturday", "sat-rows"));
    await tick();
    out.cleared = snap();
    runTimers();
    out.done = snap();
    return out;
  },
  async unchanged_count() {
    makePage({ search: "?state=all&day=today&time=any", key: DEFAULT_KEY }); boot();
    pick("lights", "1");
    respond(log.fetches[0], 200, frag("state=all&day=today&time=any&lights=1", "4 courts open today", "lit"));
    await tick(); runTimers();
    return { done: snap() };
  },
  async out_of_order() {
    makePage({ search: "", key: DEFAULT_KEY }); boot();
    pick("day", "sat");
    log.fetches[0].ignoreAbort = true;
    pick("state", "CO");
    const out = { both: snap() };
    respond(log.fetches[1], 200, frag("state=CO&day=sat&time=any", "2 courts open on Saturday", "co-sat"));
    await tick(); runTimers();
    respond(log.fetches[0], 200, frag(SAT_KEY, "5 courts open on Saturday", "stale"));
    await tick(); runTimers();
    out.done = snap();
    return out;
  },
  async url_changed_before_response() {
    makePage({ search: "", key: DEFAULT_KEY }); boot();
    pick("day", "sat");
    location.search = "?state=CO";
    respond(log.fetches[0], 200, frag(SAT_KEY, "5 courts open on Saturday", "sat"));
    await tick(); runTimers();
    return { done: snap() };
  },
  async url_changed_before_count_write() {
    makePage({ search: "", key: DEFAULT_KEY }); boot();
    pick("day", "sat");
    respond(log.fetches[0], 200, frag(SAT_KEY, "5 courts open on Saturday", "sat"));
    await tick();
    location.search = "?state=CO";
    runTimers();
    return { done: snap() };
  },
  async http_error() {
    makePage({ search: "", key: DEFAULT_KEY }); boot();
    pick("time", "eve");
    respond(log.fetches[0], 500, "oops");
    await tick();
    return { done: snap() };
  },
  async rejected() {
    makePage({ search: "", key: DEFAULT_KEY }); boot();
    pick("time", "eve");
    log.fetches[0].reject(new TypeError("network down"));
    await tick();
    return { done: snap() };
  },
  async malformed() {
    makePage({ search: "", key: DEFAULT_KEY }); boot();
    pick("time", "eve");
    respond(log.fetches[0], 200, "<p>not the fragment</p>");
    await tick();
    return { done: snap() };
  },
  async superseded_failure() {
    makePage({ search: "", key: DEFAULT_KEY }); boot();
    pick("day", "sat");
    log.fetches[0].ignoreAbort = true;
    pick("day", "tomorrow");
    log.fetches[0].reject(new TypeError("late failure"));
    respond(log.fetches[0], 500, "late 500");
    await tick();
    const out = { afterStale: snap() };
    respond(log.fetches[1], 200, frag("state=all&day=tomorrow&time=any", "3 courts open tomorrow", "tomorrow"));
    await tick(); runTimers();
    out.done = snap();
    return out;
  },
  async busy_ownership() {
    makePage({ search: "", key: DEFAULT_KEY }); boot();
    pick("day", "sat");
    log.fetches[0].ignoreAbort = true;
    pick("day", "tomorrow");
    respond(log.fetches[0], 200, frag(SAT_KEY, "x", "stale"));
    await tick(); runTimers();
    const out = { afterStale: snap() };
    respond(log.fetches[1], 200, frag("state=all&day=tomorrow&time=any", "3 courts open tomorrow", "tomorrow"));
    await tick();
    out.beforeWrite = snap();
    runTimers();
    out.done = snap();
    return out;
  },
  async busy_on_empty_body() {
    makePage({ search: "", key: "state=NJ&day=today&time=am&lights=1&parking=1", rows: null, countText: "No courts open today", picks: { state: "NJ", time: "am", lights: true, parking: true } }); boot();
    pick("parking", "0");
    const out = { requested: snap() };
    respond(log.fetches[0], 200, frag("state=NJ&day=today&time=am&lights=1", "No courts open today", null));
    await tick(); runTimers();
    out.done = snap();
    return out;
  },
  async pagehide_then_restore() {
    makePage({ search: "?state=CO", key: CO_KEY, picks: { state: "CO" } }); boot();
    pick("day", "sat");
    const out = { pending: snap() };
    fire("pagehide", { persisted: true });
    out.hidden = snap();
    // Restored from the back-forward cache on a different URL, with stale controls.
    location.search = "?day=sat";
    fire("pageshow", { persisted: true });
    out.restored = snap();
    respond(log.fetches[1], 200, frag(SAT_KEY, "5 courts open on Saturday", "sat"));
    await tick(); runTimers();
    out.done = snap();
    return out;
  },
  async pageshow_in_sync() {
    makePage({ search: "?state=CO", key: CO_KEY, picks: { state: "CO" } }); boot();
    fire("pageshow", { persisted: true });
    fire("pageshow", { persisted: false });
    fire("popstate", {});
    return { done: snap() };
  },
  async repeated_keys() {
    makePage({ search: "?day=sat&day=today&state=XX&lights=1&lights=0&parking=yes", key: DEFAULT_KEY }); boot();
    fire("pageshow", { persisted: true });
    const out = { restored: snap() };
    fire("popstate", {});
    out.again = snap();
    return out;
  },
  async interrupted_count_write() {
    makePage({ search: "", key: DEFAULT_KEY }); boot();
    pick("day", "sat");
    respond(log.fetches[0], 200, frag(SAT_KEY, "5 courts open on Saturday", "sat"));
    await tick();
    fire("pagehide", { persisted: true });
    const out = { hidden: snap() };
    fire("pageshow", { persisted: true });
    out.restored = snap();
    respond(log.fetches[1], 200, frag(SAT_KEY, "5 courts open on Saturday", "sat"));
    await tick(); runTimers();
    out.done = snap();
    return out;
  },
};

scenarios[SCENARIO]().then(
  (out) => process.stdout.write(JSON.stringify(out)),
  (err) => { process.stderr.write(String(err && err.stack || err)); process.exit(1); },
);
"""

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="Node.js is not on PATH")


@pytest.fixture(scope="module")
def harness(tmp_path_factory):
    path = tmp_path_factory.mktemp("finder-js") / "harness.cjs"
    path.write_text(HARNESS, encoding="utf-8")
    return path


def run_script(harness, scenario):
    result = subprocess.run(
        [NODE, str(harness), str(SCRIPT), scenario],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def quiet(state):
    assert state["console"] == []
    assert state["focus"] == 0
    assert state["scroll"] == 0
    assert state["sameForm"] is True
    assert state["historyLength"] == 1


@needs_node
def test_script_change_replaces_url_fetches_and_swaps_in_place(harness):
    out = run_script(harness, "change")
    requested, cleared, done = out["requested"], out["cleared"], out["done"]
    assert requested["replace"] == ["/?state=all&day=sat&time=any"]
    assert requested["search"] == "?state=all&day=sat&time=any"
    assert requested["fetches"] == ["/finder/?state=all&day=sat&time=any"]
    assert requested["busy"] == ["ul:list"]
    assert cleared["count"] == "" and cleared["rows"] == "initial"
    assert done["count"] == "5 courts open on Saturday"
    assert done["rows"] == "sat-rows"
    assert done["key"] == "state=all&day=sat&time=any"
    assert done["busy"] == []
    assert done["assign"] == []
    assert done["pendingTimers"] == 0
    assert done["checked"] == ["state=all", "day=sat", "time=any"]
    quiet(done)


@needs_node
def test_script_reannounces_an_unchanged_count(harness):
    done = run_script(harness, "unchanged_count")["done"]
    assert done["countLog"] == ["", "4 courts open today"]
    assert done["rows"] == "lit"
    assert done["replace"] == ["/?state=all&day=today&time=any&lights=1"]
    quiet(done)


@needs_node
def test_script_ignores_out_of_order_responses(harness):
    out = run_script(harness, "out_of_order")
    assert out["both"]["aborted"] == [True, False]
    assert out["both"]["replace"][-1] == "/?state=CO&day=sat&time=any"
    done = out["done"]
    assert done["rows"] == "co-sat"
    assert done["count"] == "2 courts open on Saturday"
    assert done["key"] == "state=CO&day=sat&time=any"
    assert done["assign"] == []
    quiet(done)


@pytest.mark.parametrize("scenario", ["url_changed_before_response", "url_changed_before_count_write"])
@needs_node
def test_script_drops_a_response_for_a_stale_url(harness, scenario):
    done = run_script(harness, scenario)["done"]
    assert done["rows"] == "initial"
    assert done["key"] == "state=all&day=today&time=any"
    assert done["assign"] == []
    assert done["busy"] == []
    assert done["console"] == []


@pytest.mark.parametrize("scenario", ["http_error", "rejected", "malformed"])
@needs_node
def test_script_navigates_when_the_latest_request_fails(harness, scenario):
    done = run_script(harness, scenario)["done"]
    assert done["assign"] == ["/?state=all&day=today&time=eve"]
    assert done["rows"] == "initial"
    assert done["busy"] == []
    assert done["console"] == []


@needs_node
def test_script_stays_silent_when_a_superseded_request_fails(harness):
    out = run_script(harness, "superseded_failure")
    assert out["afterStale"]["assign"] == []
    assert out["afterStale"]["busy"] == ["ul:list"]
    done = out["done"]
    assert done["rows"] == "tomorrow"
    assert done["assign"] == []
    quiet(done)


@needs_node
def test_script_busy_state_belongs_to_the_latest_request(harness):
    out = run_script(harness, "busy_ownership")
    assert out["afterStale"]["busy"] == ["ul:list"]
    assert out["afterStale"]["rows"] == "initial"
    assert out["beforeWrite"]["busy"] == ["ul:list"]
    assert out["done"]["busy"] == []
    assert out["done"]["rows"] == "tomorrow"


@needs_node
def test_script_marks_the_empty_body_busy(harness):
    out = run_script(harness, "busy_on_empty_body")
    assert out["requested"]["busy"] == ["div:body"]
    assert out["done"]["busy"] == []
    assert out["done"]["empty"] is True
    assert out["done"]["key"] == "state=NJ&day=today&time=am&lights=1"


@needs_node
def test_script_reconciles_after_pagehide_and_restore(harness):
    out = run_script(harness, "pagehide_then_restore")
    assert out["hidden"]["aborted"] == [True]
    assert out["hidden"]["busy"] == []
    restored = out["restored"]
    assert restored["checked"] == ["state=all", "day=sat", "time=any"]
    assert restored["fetches"][-1] == "/finder/?day=sat"
    assert restored["replace"] == ["/?state=CO&day=sat&time=any"]  # only the earlier change
    done = out["done"]
    assert done["rows"] == "sat" and done["key"] == "state=all&day=sat&time=any"
    assert done["assign"] == []
    quiet(done)


@needs_node
def test_script_does_nothing_when_restored_page_matches_the_url(harness):
    done = run_script(harness, "pageshow_in_sync")["done"]
    assert done["fetches"] == []
    assert done["replace"] == []
    quiet(done)


@needs_node
def test_script_normalizes_repeated_and_invalid_keys(harness):
    out = run_script(harness, "repeated_keys")
    restored = out["restored"]
    assert restored["checked"] == ["state=all", "day=sat", "time=any", "lights=1"]
    assert restored["fetches"] == ["/finder/?day=sat&day=today&state=XX&lights=1&lights=0&parking=yes"]
    assert restored["replace"] == []
    assert out["again"]["fetches"] == restored["fetches"]  # no duplicate for the same URL


@needs_node
def test_script_refetches_after_an_interrupted_count_write(harness):
    out = run_script(harness, "interrupted_count_write")
    assert out["hidden"]["pendingTimers"] == 0
    assert out["restored"]["fetches"] == [
        "/finder/?state=all&day=sat&time=any",
        "/finder/?state=all&day=sat&time=any",
    ]
    done = out["done"]
    assert done["count"] == "5 courts open on Saturday"
    assert done["rows"] == "sat"
    quiet(done)
