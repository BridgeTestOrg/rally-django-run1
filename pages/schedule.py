"""Court schedule logic: hours, closures, slots, status and the next open slot.

Pure functions over validated ``Court`` values and an explicit ``instant``.
This module reads no clock, cache or network and never imports the court
loader (``pages.courts``); status copy comes from ``pages.content``. Every
calculation is in the court's own time zone, and instants are compared after
normalizing to UTC (never as same-zone wall times).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime

from pages import formatting
from pages.content import fill, get_content
from pages.zoned import (
    add_local_days,
    iso_with_offset,
    local_parts,
    weekday_key,
    zoned_instant,
)

DAYS = ("today", "tomorrow", "sat")
SATURDAY_INDEX = 5  # date.weekday() for Saturday
NEXT_OPEN_HORIZON_DAYS = 7  # scan local days 0 through 7 inclusive


def hhmm_minutes(hhmm: str) -> int:
    hour, minute = hhmm.split(":")
    return int(hour) * 60 + int(minute)


@dataclass(frozen=True)
class Hours:
    """Daily opening hours as local ``HH:MM`` wall times."""

    open: str
    close: str

    @property
    def open_minutes(self) -> int:
        return hhmm_minutes(self.open)

    @property
    def close_minutes(self) -> int:
        return hhmm_minutes(self.close)


@dataclass(frozen=True)
class Closure:
    """A whole local date on which a court is closed."""

    date: str  # "YYYY-MM-DD", local to the court
    reason: str


@dataclass(frozen=True)
class Court:
    """One validated court record, with its applicable opening hours."""

    id: str
    name: str
    city: str
    state: str
    timezone: str
    lat: float
    lon: float
    courts: int
    lights: bool
    parking: bool
    slots: Mapping[str, tuple[str, ...]]  # "mon" ... "sun" -> local HH:MM starts
    closures: tuple[Closure, ...]
    hours: Hours


@dataclass(frozen=True)
class Slot:
    hhmm: str  # local "HH:MM"
    at: datetime  # the aware start instant, in the court's zone


@dataclass(frozen=True)
class Status:
    closed: bool
    status_text: str
    closed_reason: str | None


@dataclass(frozen=True)
class NextOpen:
    court_id: str
    court_name: str
    time: str  # ISO 8601 with the court's local offset


def _utc(instant: datetime) -> datetime:
    if not isinstance(instant, datetime) or instant.utcoffset() is None:
        raise ValueError("instant must be an aware datetime")
    return instant.astimezone(UTC)


def hours(court: Court) -> Hours:
    """Return the opening hours attached to the court (by its lights)."""
    return court.hours


def closure_on(court: Court, local_date: str) -> Closure | None:
    """Return the court's closure on that local date, or ``None``."""
    for closure in court.closures:
        if closure.date == local_date:
            return closure
    return None


def target_date(day: str, court: Court, instant: datetime) -> str:
    """Resolve ``today``, ``tomorrow`` or ``sat`` to the court's local date.

    ``sat`` is the coming Saturday, or today when it is already Saturday
    locally.
    """
    today = local_parts(instant, court.timezone).date
    if day == "today":
        return today
    if day == "tomorrow":
        return add_local_days(today, 1)
    if day == "sat":
        offset = (SATURDAY_INDEX - date.fromisoformat(today).weekday()) % 7
        return add_local_days(today, offset)
    raise ValueError(f"unknown day {day!r}")


def _day_slots(court: Court, local_date: str) -> list[Slot]:
    """That local date's slots in source order; none on a closure date."""
    if closure_on(court, local_date) is not None:
        return []
    return [
        Slot(hhmm, zoned_instant(local_date, hhmm, court.timezone))
        for hhmm in court.slots[weekday_key(local_date)]
    ]


def slots_for(court: Court, day: str, instant: datetime) -> list[Slot]:
    """Return the court's slots for ``day``.

    On the court's local today (``today``, or ``sat`` on a Saturday) only
    slots starting strictly after ``instant`` are kept, to the second.
    """
    target = target_date(day, court, instant)
    slots = _day_slots(court, target)
    if target == local_parts(instant, court.timezone).date:
        now_utc = _utc(instant)
        slots = [slot for slot in slots if _utc(slot.at) > now_utc]
    return slots


def open_now(court: Court, instant: datetime) -> bool:
    """True from opening (inclusive) to closing (exclusive) on a non-closure day."""
    parts = local_parts(instant, court.timezone)
    if closure_on(court, parts.date) is not None:
        return False
    court_hours = hours(court)
    return court_hours.open_minutes <= parts.minutes < court_hours.close_minutes


def status(court: Court, day: str, instant: datetime) -> Status:
    """The court's status line for ``day``, using ``content.finder`` copy."""
    finder = get_content()["finder"]
    target = target_date(day, court, instant)
    closure = closure_on(court, target)
    if closure is not None:
        day_name = formatting.weekday(
            zoned_instant(target, "12:00", court.timezone), court.timezone
        )
        text = fill(finder["statusClosure"], {"dayName": day_name, "reason": closure.reason})
        return Status(closed=True, status_text=text, closed_reason=closure.reason)

    parts = local_parts(instant, court.timezone)
    court_hours = hours(court)
    if target == parts.date:
        if parts.minutes >= court_hours.close_minutes:
            return Status(True, finder["statusClosedNow"], None)
        if parts.minutes >= court_hours.open_minutes:
            close_at = zoned_instant(target, court_hours.close, court.timezone)
            text = fill(
                finder["statusOpenUntil"],
                {"time": formatting.hour(close_at, court.timezone)},
            )
            return Status(False, text, None)
        # Before opening: closed for now, but today's slots are still listed.
        return Status(False, finder["statusClosedNow"], None)

    key = "statusHoursWithLights" if court.lights else "statusHoursWithoutLights"
    return Status(False, finder[key], None)


def next_open_for_city(courts, instant: datetime) -> NextOpen | None:
    """The earliest slot across ``courts`` starting strictly after ``instant``.

    Scans each court's local days 0 through 7, skipping closure dates. Ties go
    to the earlier court in the given (file) order. Returns ``None`` when no
    slot starts in that window.
    """
    now_utc = _utc(instant)
    best: tuple[datetime, Court, Slot] | None = None
    for court in courts:
        today = local_parts(instant, court.timezone).date
        for n in range(NEXT_OPEN_HORIZON_DAYS + 1):
            for slot in _day_slots(court, add_local_days(today, n)):
                at = _utc(slot.at)
                if at > now_utc and (best is None or at < best[0]):
                    best = (at, court, slot)
    if best is None:
        return None
    _, court, slot = best
    return NextOpen(court.id, court.name, iso_with_offset(slot.at, court.timezone))
