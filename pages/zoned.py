"""Court-local calendar and wall-time helpers, using zoneinfo only.

Every helper works in an explicit IANA time zone, so results never depend on
the process or server time zone. Instants passed in must be aware; a naive
datetime is rejected rather than read in the server's zone.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass(frozen=True)
class LocalParts:
    """An instant seen on a zone's wall clock."""

    date: str  # "YYYY-MM-DD"
    weekday: str  # "mon" ... "sun"
    minutes: int  # minutes since local midnight
    seconds: int  # the local second within the minute


def _require_aware(instant: datetime) -> None:
    if not isinstance(instant, datetime) or instant.utcoffset() is None:
        raise ValueError("instant must be an aware datetime")


def _parse_hhmm(hhmm: str) -> time:
    hour, minute = hhmm.split(":")
    return time(int(hour), int(minute))


def weekday_key(local_date: str) -> str:
    """Return "mon" ... "sun" for a "YYYY-MM-DD" calendar date."""
    return WEEKDAY_KEYS[date.fromisoformat(local_date).weekday()]


def local_parts(instant: datetime, tz: str) -> LocalParts:
    """Return the local date, weekday, minutes and seconds of ``instant`` in ``tz``."""
    _require_aware(instant)
    local = instant.astimezone(ZoneInfo(tz))
    return LocalParts(
        date=local.date().isoformat(),
        weekday=WEEKDAY_KEYS[local.weekday()],
        minutes=local.hour * 60 + local.minute,
        seconds=local.second,
    )


def _round_trips(candidate: datetime, wall: datetime, zone: ZoneInfo) -> bool:
    back = candidate.astimezone(UTC).astimezone(zone)
    return back.replace(tzinfo=None) == wall


def zoned_instant(local_date: str, hhmm: str, tz: str) -> datetime:
    """Return the aware instant for a local date and ``HH:MM`` wall time in ``tz``.

    An ambiguous fall-back time resolves to its first occurrence (``fold=0``).
    A time inside a spring-forward gap resolves to the first valid instant
    after it: the moment the clocks jump (for example 02:30 on a US
    spring-forward day gives 03:00 daylight time).
    """
    zone = ZoneInfo(tz)
    wall = datetime.combine(date.fromisoformat(local_date), _parse_hhmm(hhmm))
    for fold in (0, 1):
        candidate = wall.replace(tzinfo=zone, fold=fold)
        if _round_trips(candidate, wall, zone):
            return candidate
    # A gap: the two folds map to UTC instants on either side of the
    # transition. Search the whole seconds between them for the first instant
    # whose wall time is at or after the requested one.
    low = wall.replace(tzinfo=zone, fold=1).astimezone(UTC)
    high = wall.replace(tzinfo=zone, fold=0).astimezone(UTC)
    if low > high:
        low, high = high, low
    lo, hi = 0, int((high - low).total_seconds())
    while lo < hi:
        mid = (lo + hi) // 2
        local = (low + timedelta(seconds=mid)).astimezone(zone)
        if local.replace(tzinfo=None) >= wall:
            hi = mid
        else:
            lo = mid + 1
    return (low + timedelta(seconds=lo)).astimezone(zone)


def iso_with_offset(instant: datetime, tz: str) -> str:
    """Serialize in ``tz`` to the second with a numeric offset, never ``Z``."""
    _require_aware(instant)
    return instant.astimezone(ZoneInfo(tz)).isoformat(timespec="seconds")


def add_local_days(local_date: str, n: int) -> str:
    """Add ``n`` calendar days to a "YYYY-MM-DD" date (never 24-hour multiples)."""
    return (date.fromisoformat(local_date) + timedelta(days=n)).isoformat()
