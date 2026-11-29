"""Court finder filters, parsed from a query string or a plain dict (pure)."""

from dataclasses import dataclass

STATES = ("all", "CO", "CA", "NJ")
DAYS = ("today", "tomorrow", "sat")
TIMES = ("any", "am", "pm", "eve")

NOON = 12 * 60
FIVE_PM = 17 * 60


@dataclass(frozen=True)
class Filters:
    state: str = "all"
    day: str = "today"
    time: str = "any"
    lights: bool = False
    parking: bool = False


def _first(params, key):
    """The first value for ``key``: ``getlist(key)[0]`` for a QueryDict."""
    if hasattr(params, "getlist"):
        values = params.getlist(key)
        return values[0] if values else None
    return params.get(key)


def _choice(params, key, choices):
    value = _first(params, key)
    if isinstance(value, str) and value in choices:
        return value
    return choices[0]


def parse_filters(params) -> Filters:
    """Parse ``state``, ``day``, ``time``, ``lights`` and ``parking``.

    Unknown or invalid values fall back to ``all``, ``today``, ``any`` and
    ``False``; ``lights`` and ``parking`` are true only for the exact value
    ``"1"``. Values are never coerced.
    """
    return Filters(
        state=_choice(params, "state", STATES),
        day=_choice(params, "day", DAYS),
        time=_choice(params, "time", TIMES),
        lights=_first(params, "lights") == "1",
        parking=_first(params, "parking") == "1",
    )


def in_time_bucket(hhmm: str, time: str) -> bool:
    """Whether a local ``HH:MM`` start falls in the ``time`` bucket.

    ``am`` is before 12:00, ``pm`` is 12:00 to 16:59, ``eve`` is 17:00 or
    later, and ``any`` accepts every start.
    """
    hour, minute = hhmm.split(":")
    minutes = int(hour) * 60 + int(minute)
    if time == "any":
        return True
    if time == "am":
        return minutes < NOON
    if time == "pm":
        return NOON <= minutes < FIVE_PM
    if time == "eve":
        return minutes >= FIVE_PM
    raise ValueError(f"unknown time bucket {time!r}")
