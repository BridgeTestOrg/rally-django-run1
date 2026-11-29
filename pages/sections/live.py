"""The Live conditions section.

``/`` renders only the static shell: the heading, a loading stamp and a
skeleton grid. It never reads the clock, the weather or the database, so a slow
weather service cannot hold up the page. After load, ``live/live.js`` requests
``GET /live/``, which reads the clock once, calls ``get_conditions`` and
renders the ``cards`` partial of the same template.

Every visible string comes from ``content.live`` (and the city names from
``content.hero.card.byTimeZone``).
"""

import logging
from collections.abc import Sequence
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.shortcuts import render
from django.urls import path
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from pages import formatting
from pages.clock import now
from pages.conditions import ConditionsEntry, get_conditions
from pages.content import fill, get_content
from pages.schedule import NextOpen

logger = logging.getLogger(__name__)

TEMPLATE = "pages/sections/live.html"

# Verdict values map to content keys; ``not_today`` is camelCased explicitly.
VERDICT_KEYS = {"playable": "playable", "breezy": "breezy", "not_today": "notToday"}

# The stamp slot reserves room for the widest loaded stamp. Ages come from a
# forecast cached for at most 10 minutes, so two digits are the widest case.
_SAMPLE_MINUTES = 10

_MINUTE = timedelta(minutes=1)


def _live() -> dict:
    return get_content()["live"]


def _aware(iso: str) -> datetime:
    value = datetime.fromisoformat(iso)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"expected an ISO time with an offset, got {iso!r}")
    return value


def _age_minutes(then: datetime, instant: datetime) -> int:
    """Whole minutes from ``then`` to ``instant``, floored; never negative."""
    return max(0, (instant - then) // _MINUTE)


def next_open_text(next_open: NextOpen | None, tz: str, instant: datetime) -> str:
    """The next-open line, worded by the slot's calendar day in ``tz``.

    Whole local dates are compared, never 24-hour differences.
    """
    live = _live()
    if next_open is None:
        return live["noOpenSlot"]
    slot = _aware(next_open.time)
    zone = ZoneInfo(tz)
    days = (slot.astimezone(zone).date() - instant.astimezone(zone).date()).days
    values = {"court": next_open.court_name, "time": formatting.time(slot, tz)}
    if days <= 0:
        return fill(live["nextOpen"], values)
    if days == 1:
        return fill(live["nextOpenTomorrow"], values)
    values["weekday"] = formatting.weekday(slot, tz)
    return fill(live["nextOpenLater"], values)


def down_stamp_text(checked_at: datetime, instant: datetime) -> str:
    """The all-unavailable stamp: always ``stampDown``, even at 0 minutes."""
    return fill(_live()["stampDown"], {"minutes": _age_minutes(checked_at, instant)})


def stamp_text(entries: Sequence[ConditionsEntry], instant: datetime) -> str:
    """The freshness stamp.

    With any city available, the age is that of the oldest available
    ``updated_at``; with none, the age of the newest ``checked_at``.
    """
    live = _live()
    updated = [_aware(e.updated_at) for e in entries if e.available and e.updated_at]
    if updated:
        age = _age_minutes(min(updated), instant)
        if age == 0:
            return live["stampJustNow"]
        return fill(live["stamp"], {"minutes": age})
    checked = [_aware(e.checked_at) for e in entries]
    return down_stamp_text(max(checked) if checked else instant, instant)


def _card(entry: ConditionsEntry, instant: datetime, content: dict) -> dict:
    live = content["live"]
    card = {
        "city_name": content["hero"]["card"]["byTimeZone"][entry.time_zone]["name"],
        "local_time": fill(
            live["localTime"], {"time": formatting.time(instant, entry.time_zone)}
        ),
    }
    # No slot comes first: such a city has nothing to fetch, so no weather.
    if entry.next_open is None:
        card.update(kind="no_slot", next_open=live["noOpenSlot"])
    elif not entry.available:
        card.update(
            kind="unavailable",
            message=fill(live["cityUnavailable"], {"city": entry.city}),
            note=live["cityUnavailableNote"],
        )
    else:
        card.update(
            kind="available",
            verdict=entry.verdict,
            verdict_label=live["verdicts"][VERDICT_KEYS[entry.verdict]],
            stats=[
                (live["labels"][key], fill(live["units"][key], {"value": value}))
                for key, value in (
                    ("temp", entry.temp_f),
                    ("wind", entry.wind_mph),
                    ("rain", entry.rain_pct),
                )
            ],
            next_open=next_open_text(entry.next_open, entry.time_zone, instant),
        )
    return card


def fragment_context(entries: Sequence[ConditionsEntry], instant: datetime) -> dict:
    """The ``cards`` partial's context, keeping the CO, CA, NJ order."""
    content = get_content()
    with_slot = [entry for entry in entries if entry.next_open is not None]
    all_down = bool(with_slot) and not any(entry.available for entry in with_slot)
    return {
        "stamp": stamp_text(entries, instant),
        "stamp_fresh": any(entry.available for entry in entries),
        "notice": all_down,
        "cards": [] if all_down else [_card(entry, instant, content) for entry in entries],
    }


def section_context(request) -> dict:
    """Static values for ``/``: no clock, no weather, no database."""
    live = _live()
    samples = (
        live["stampJustNow"],
        fill(live["stamp"], {"minutes": _SAMPLE_MINUTES}),
        fill(live["stampDown"], {"minutes": _SAMPLE_MINUTES}),
    )
    return {"stamp_sample": max(samples, key=len)}


@never_cache
@require_GET
def fragment(request):
    """``GET /live/``: the stamp and the cards or notice, always 200."""
    instant = now()
    try:
        entries = get_conditions(instant)
    except Exception:
        logger.exception("Live conditions failed; rendering the unavailable notice.")
        context = {
            "stamp": down_stamp_text(instant, instant),
            "stamp_fresh": False,
            "notice": True,
            "cards": [],
        }
    else:
        context = fragment_context(entries, instant)
    return render(request, f"{TEMPLATE}#cards", {"live": context})


urlpatterns = [
    path("live/", fragment, name="live-fragment"),
]
