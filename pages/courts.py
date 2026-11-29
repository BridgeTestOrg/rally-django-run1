"""The six-court catalog and the two court queries.

``data/courts.json`` is read-only reference data shipped with the code. This
module is its only reader: it loads the file once per process, validates its
shape (raising ``ImproperlyConfigured`` on a malformed file, which the
``pages.E002`` system check reports), and exposes the courts in file order.
"""

import functools
import json
import math
import re
import threading
from dataclasses import dataclass
from datetime import date, datetime
from types import MappingProxyType
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from pages.filters import Filters, in_time_bucket
from pages.schedule import (
    Closure,
    Court,
    Hours,
    Slot,
    hhmm_minutes,
    open_now,
    slots_for,
    status,
    target_date,
)
from pages.zoned import WEEKDAY_KEYS, local_parts

LAUNCH_STATES = ("CO", "CA", "NJ")
EXPECTED_HOURS = {
    "withLights": Hours("07:00", "22:00"),
    "withoutLights": Hours("07:00", "19:00"),
}

_HHMM = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d\Z")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")


def court_data_path():
    return settings.BASE_DIR / "data" / "courts.json"


@dataclass(frozen=True)
class _Snapshot:
    courts: tuple[Court, ...]
    opening_hours: MappingProxyType


_lock = threading.Lock()


@functools.cache
def _load_court_data() -> _Snapshot:
    """Read and validate the court file once per process (cached on success)."""
    path = court_data_path()
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ImproperlyConfigured(f"Cannot read court data file {path}: {exc}") from exc
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ImproperlyConfigured(f"Court data file {path} is not valid UTF-8.") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ImproperlyConfigured(f"Court data file {path} is not valid JSON: {exc}") from exc
    return _validate(data, path)


def _snapshot() -> _Snapshot:
    # functools.cache does not stop two first callers from both parsing.
    with _lock:
        return _load_court_data()


def get_courts() -> list[Court]:
    """Return the courts in file order (a new list; each Court is immutable)."""
    return list(_snapshot().courts)


def __getattr__(name):
    # OPENING_HOURS is resolved lazily so importing this module (from the URL
    # configuration or the system checks) never loads the file early.
    if name == "OPENING_HOURS":
        return _snapshot().opening_hours
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# Validation


def _fail(path, where, message):
    raise ImproperlyConfigured(f"Court data file {path}: {where}: {message}")


def _field(obj, key, path, where):
    if not isinstance(obj, dict) or key not in obj:
        _fail(path, where, f"missing {key!r}")
    return obj[key]


def _string(obj, key, path, where):
    value = _field(obj, key, path, where)
    if not isinstance(value, str) or not value.strip():
        _fail(path, where, f"{key!r} must be a non-empty string")
    return value


def _number(obj, key, path, where, low, high):
    value = _field(obj, key, path, where)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail(path, where, f"{key!r} must be a number")
    if not math.isfinite(value) or not low <= value <= high:
        _fail(path, where, f"{key!r} must be between {low} and {high}")
    return float(value)


def _flag(obj, key, path, where):
    value = _field(obj, key, path, where)
    if not isinstance(value, bool):
        _fail(path, where, f"{key!r} must be true or false")
    return value


def _hhmm(value, path, where):
    if not isinstance(value, str) or not _HHMM.match(value):
        _fail(path, where, f"{value!r} must be a 24-hour HH:MM time")
    return value


def _local_date(value, path, where):
    if not isinstance(value, str) or not _DATE.match(value):
        _fail(path, where, f"{value!r} must be a YYYY-MM-DD date")
    try:
        date.fromisoformat(value)
    except ValueError:
        _fail(path, where, f"{value!r} is not a real date")
    return value


def _validate_hours(data, path):
    raw = _field(data, "openingHours", path, "root")
    if not isinstance(raw, dict):
        _fail(path, "openingHours", "must be an object")
    hours = {}
    for key, expected in EXPECTED_HOURS.items():
        where = f"openingHours.{key}"
        entry = _field(raw, key, path, "openingHours")
        value = Hours(
            _hhmm(_field(entry, "open", path, where), path, f"{where}.open"),
            _hhmm(_field(entry, "close", path, where), path, f"{where}.close"),
        )
        if value != expected:
            _fail(path, where, f"must be {expected.open}-{expected.close}")
        hours[key] = value
    return MappingProxyType(hours)


def _validate_court(raw, index, opening_hours, path):
    where = f"courts[{index}]"
    if not isinstance(raw, dict):
        _fail(path, where, "must be an object")
    court_id = _string(raw, "id", path, where)
    where = f"court {court_id!r}"
    name = _string(raw, "name", path, where)
    city = _string(raw, "city", path, where)
    state = _string(raw, "state", path, where)
    if state not in LAUNCH_STATES:
        _fail(path, where, f"'state' must be one of {LAUNCH_STATES}")
    tz = _string(raw, "timezone", path, where)
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        _fail(path, where, f"'timezone' {tz!r} is not a known IANA time zone")
    lat = _number(raw, "lat", path, where, -90, 90)
    lon = _number(raw, "lon", path, where, -180, 180)
    count = _field(raw, "courts", path, where)
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        _fail(path, where, "'courts' must be a positive integer")
    lights = _flag(raw, "lights", path, where)
    parking = _flag(raw, "parking", path, where)
    court_hours = opening_hours["withLights" if lights else "withoutLights"]

    slots_raw = _field(raw, "slots", path, where)
    if not isinstance(slots_raw, dict) or set(slots_raw) != set(WEEKDAY_KEYS):
        _fail(path, where, f"'slots' must have exactly the keys {WEEKDAY_KEYS}")
    slots = {}
    for weekday in WEEKDAY_KEYS:
        starts = slots_raw[weekday]
        day_where = f"{where} slots.{weekday}"
        if not isinstance(starts, list):
            _fail(path, day_where, "must be a list")
        for start in starts:
            _hhmm(start, path, day_where)
            minutes = hhmm_minutes(start)
            if not court_hours.open_minutes <= minutes < court_hours.close_minutes:
                _fail(
                    path,
                    day_where,
                    f"slot {start} is outside opening hours "
                    f"{court_hours.open}-{court_hours.close}",
                )
        if len(set(starts)) != len(starts):
            _fail(path, day_where, "has a duplicate slot")
        slots[weekday] = tuple(starts)

    closures_raw = _field(raw, "closures", path, where)
    if not isinstance(closures_raw, list):
        _fail(path, where, "'closures' must be a list")
    closures = []
    for i, entry in enumerate(closures_raw):
        closure_where = f"{where} closures[{i}]"
        closures.append(
            Closure(
                _local_date(_field(entry, "date", path, closure_where), path, closure_where),
                _string(entry, "reason", path, closure_where),
            )
        )
    dates = [closure.date for closure in closures]
    if len(set(dates)) != len(dates):
        _fail(path, where, "has two closures on the same date")

    return Court(
        id=court_id,
        name=name,
        city=city,
        state=state,
        timezone=tz,
        lat=lat,
        lon=lon,
        courts=count,
        lights=lights,
        parking=parking,
        slots=MappingProxyType(slots),
        closures=tuple(closures),
        hours=court_hours,
    )


def _validate(data, path) -> _Snapshot:
    if not isinstance(data, dict):
        _fail(path, "root", "must be an object")
    opening_hours = _validate_hours(data, path)
    raw_courts = _field(data, "courts", path, "root")
    if not isinstance(raw_courts, list) or not raw_courts:
        _fail(path, "courts", "must be a non-empty list")
    courts = tuple(
        _validate_court(raw, i, opening_hours, path) for i, raw in enumerate(raw_courts)
    )
    ids = [court.id for court in courts]
    if len(set(ids)) != len(ids):
        _fail(path, "courts", "court ids must be unique")
    for state in LAUNCH_STATES:
        group = [court for court in courts if court.state == state]
        if not group:
            _fail(path, "courts", f"no court in {state}")
        if len({(court.city, court.timezone) for court in group}) != 1:
            _fail(path, "courts", f"courts in {state} must share one city and time zone")
    return _Snapshot(courts=courts, opening_hours=opening_hours)


# Queries


@dataclass(frozen=True)
class CourtRow:
    id: str
    name: str
    city: str
    state: str
    time_zone: str
    courts: int
    lights: bool
    parking: bool
    closed: bool
    status_text: str
    closed_reason: str | None  # the closure reason for the row's target date
    slots: list[Slot]


@dataclass(frozen=True)
class CourtQuery:
    rows: list[CourtRow]
    count: int  # rows with closed=False


def _matching(filters: Filters) -> list[Court]:
    """Courts matching state, lights and parking, in file order."""
    return [
        court
        for court in get_courts()
        if (filters.state == "all" or court.state == filters.state)
        and (court.lights or not filters.lights)
        and (court.parking or not filters.parking)
    ]


def query_courts(filters: Filters, instant: datetime) -> CourtQuery:
    """The finder's rows for ``filters.day``.

    A closed row is kept with no slots; any other court is kept only when a
    slot in the time bucket remains.
    """
    rows = []
    for court in _matching(filters):
        court_status = status(court, filters.day, instant)
        if court_status.closed:
            slots = []
        else:
            slots = [
                slot
                for slot in slots_for(court, filters.day, instant)
                if in_time_bucket(slot.hhmm, filters.time)
            ]
            if not slots:
                continue
        rows.append(
            CourtRow(
                id=court.id,
                name=court.name,
                city=court.city,
                state=court.state,
                time_zone=court.timezone,
                courts=court.courts,
                lights=court.lights,
                parking=court.parking,
                closed=court_status.closed,
                status_text=court_status.status_text,
                closed_reason=court_status.closed_reason,
                slots=slots,
            )
        )
    return CourtQuery(rows=rows, count=sum(1 for row in rows if not row.closed))


def courts_api(filters: Filters, instant: datetime) -> list[dict]:
    """One ``/api/courts`` entry per court matching state, lights and parking.

    ``filters.day`` is validated but ignored: every entry carries ``today``,
    ``tomorrow`` and ``sat`` slot lists narrowed by ``filters.time``. A
    closure date, or today when the court is closed now, gives ``[]``.
    """
    entries = []
    for court in _matching(filters):
        today = local_parts(instant, court.timezone).date
        today_status = status(court, "today", instant)
        slots = {}
        for day in ("today", "tomorrow", "sat"):
            if today_status.closed and target_date(day, court, instant) == today:
                slots[day] = []
                continue
            slots[day] = [
                slot.hhmm
                for slot in slots_for(court, day, instant)
                if in_time_bucket(slot.hhmm, filters.time)
            ]
        entries.append(
            {
                "id": court.id,
                "name": court.name,
                "city": court.city,
                "state": court.state,
                "timezone": court.timezone,
                "courts": court.courts,
                "lights": court.lights,
                "parking": court.parking,
                "openNow": open_now(court, instant),
                "status": today_status.status_text,
                "closedReason": today_status.closed_reason,
                "slots": slots,
            }
        )
    return entries
