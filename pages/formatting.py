"""Court-local display formatting, per ``content.formats``.

Every helper takes an aware datetime and an IANA time zone name and converts
with zoneinfo. Text is composed from the numbers (no locale-dependent strftime
directives), so output never depends on the process or server time zone.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

_MONTHS = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)  # fmt: skip
_WEEKDAYS = (
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
)  # fmt: skip


def _local(instant: datetime, tz: str) -> datetime:
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("instant must be an aware datetime")
    return instant.astimezone(ZoneInfo(tz))


def _hour12(local: datetime) -> tuple[int, str]:
    return (local.hour % 12 or 12), ("am" if local.hour < 12 else "pm")


def time(instant: datetime, tz: str) -> str:
    """Format like "6:00 pm": 12-hour, no leading zero, two-digit minutes, lower-case am/pm."""
    local = _local(instant, tz)
    hour, meridiem = _hour12(local)
    return f"{hour}:{local.minute:02d} {meridiem}"


def hour(instant: datetime, tz: str) -> str:
    """Format like "10 pm": 12-hour, hour only, lower-case am/pm."""
    hour_, meridiem = _hour12(_local(instant, tz))
    return f"{hour_} {meridiem}"


def date(instant: datetime, tz: str) -> str:
    """Format like "2 Nov": day without a leading zero, then the three-letter month."""
    local = _local(instant, tz)
    return f"{local.day} {_MONTHS[local.month - 1]}"


def weekday(instant: datetime, tz: str) -> str:
    """Format like "Saturday": the full weekday name."""
    return _WEEKDAYS[_local(instant, tz).weekday()]
