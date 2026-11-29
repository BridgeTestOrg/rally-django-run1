"""The app's single clock."""

import re
from datetime import datetime

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone

# A terminal "Z" or "+HH:MM" / "-HH:MM" offset.
_EXPLICIT_OFFSET = re.compile(r"(?:Z|[+-]\d{2}:\d{2})\Z")

_FORMAT_HINT = (
    "an ISO-8601 date and time with an explicit offset, "
    "for example 2026-11-17T17:40:00-07:00 or 2026-11-18T00:40:00Z"
)


def now() -> datetime:
    """Return the current instant as an aware datetime.

    This is the only clock read in the app: every time-dependent path calls it.
    When ``settings.RALLY_NOW`` is set, it replaces the clock and is returned
    with its own offset; it is read and parsed on every call, so a changed
    setting takes effect immediately. Otherwise ``django.utils.timezone.now()``
    is returned.

    Raises ImproperlyConfigured naming RALLY_NOW when the override does not
    parse or has no explicit offset.
    """
    raw = settings.RALLY_NOW
    if not raw:
        return timezone.now()
    if not isinstance(raw, str) or not _EXPLICIT_OFFSET.search(raw):
        raise ImproperlyConfigured(
            f"RALLY_NOW={raw!r} is invalid: expected {_FORMAT_HINT}."
        )
    try:
        instant = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ImproperlyConfigured(
            f"RALLY_NOW={raw!r} is invalid: expected {_FORMAT_HINT}."
        ) from exc
    if instant.utcoffset() is None:
        raise ImproperlyConfigured(
            f"RALLY_NOW={raw!r} is invalid: expected {_FORMAT_HINT}."
        )
    return instant
