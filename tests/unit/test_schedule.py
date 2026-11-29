from dataclasses import replace
from datetime import UTC, datetime
from types import MappingProxyType
from zoneinfo import ZoneInfo

import pytest

from pages.courts import get_courts
from pages.schedule import (
    Closure,
    NextOpen,
    Status,
    closure_on,
    hours,
    next_open_for_city,
    open_now,
    slots_for,
    status,
    target_date,
)
from pages.zoned import WEEKDAY_KEYS


def court(court_id):
    return next(c for c in get_courts() if c.id == court_id)


def city(state):
    return [c for c in get_courts() if c.state == state]


def at(iso):
    return datetime.fromisoformat(iso)


def hhmms(slots):
    return [slot.hhmm for slot in slots]


def with_slots(base, closures=(), **by_day):
    slots = {day: tuple(by_day.get(day, ())) for day in WEEKDAY_KEYS}
    return replace(base, slots=MappingProxyType(slots), closures=tuple(closures))


# Hours and closures


def test_hours_with_and_without_lights():
    assert (hours(court("northridge-park")).open, hours(court("northridge-park")).close) == (
        "07:00", "22:00",
    )  # fmt: skip
    assert (hours(court("redstone-park")).open, hours(court("redstone-park")).close) == (
        "07:00", "19:00",
    )  # fmt: skip


def test_closures_by_local_date():
    memorial = court("memorial-park")
    assert closure_on(memorial, "2026-11-21") == Closure("2026-11-21", "resurfacing")
    assert closure_on(memorial, "2026-11-20") is None
    assert closure_on(court("ocean-park"), "2026-11-21") is None


def test_closure_follows_the_court_local_date():
    memorial = court("memorial-park")
    # 07:30 UTC on the 21st is still the 20th in Los Angeles.
    friday_night = datetime(2026, 11, 21, 7, 30, tzinfo=UTC)
    assert target_date("today", memorial, friday_night) == "2026-11-20"
    assert open_now(memorial, friday_night) is False  # 23:30 local, after close
    assert status(memorial, "today", friday_night).closed_reason is None
    saturday = datetime(2026, 11, 21, 17, 0, tzinfo=UTC)  # 09:00 local
    assert open_now(memorial, saturday) is False
    assert slots_for(memorial, "today", saturday) == []


# Local time in another zone than the server


@pytest.mark.parametrize("process_zone", ["UTC", "America/New_York"])
def test_local_time_per_court_zone(process_tz, process_zone, comp_instant):
    process_tz(process_zone)
    assert hhmms(slots_for(court("northridge-park"), "today", comp_instant)) == ["18:00", "20:30"]
    assert hhmms(slots_for(court("ocean-park"), "today", comp_instant)) == ["17:00", "19:30"]
    assert hhmms(slots_for(court("pier-a-park"), "today", comp_instant)) == ["20:30"]
    northridge_slot = slots_for(court("northridge-park"), "today", comp_instant)[0]
    assert northridge_slot.at.isoformat() == "2026-11-17T18:00:00-07:00"


def test_target_dates(comp_instant):
    northridge = court("northridge-park")
    assert target_date("today", northridge, comp_instant) == "2026-11-17"
    assert target_date("tomorrow", northridge, comp_instant) == "2026-11-18"
    assert target_date("sat", northridge, comp_instant) == "2026-11-21"
    with pytest.raises(ValueError):
        target_date("someday", northridge, comp_instant)


def test_saturday_is_today_on_a_saturday():
    northridge = court("northridge-park")
    saturday = at("2026-11-21T10:00:00-07:00")
    assert target_date("sat", northridge, saturday) == "2026-11-21"
    # The strict-after rule applies because Saturday is the local today.
    assert hhmms(slots_for(northridge, "sat", saturday)) == ["14:00"]
    assert hhmms(slots_for(northridge, "tomorrow", saturday)) == ["10:00", "15:30"]
    sunday = at("2026-11-22T10:00:00-07:00")
    assert target_date("sat", northridge, sunday) == "2026-11-28"


# Strict-after, to the second


def test_strict_after_with_seconds():
    northridge = court("northridge-park")
    assert hhmms(slots_for(northridge, "today", at("2026-11-17T17:59:30-07:00"))) == [
        "18:00", "20:30",
    ]  # fmt: skip
    assert hhmms(slots_for(northridge, "today", at("2026-11-17T17:59:59-07:00")))[0] == "18:00"
    assert hhmms(slots_for(northridge, "today", at("2026-11-17T18:00:00-07:00"))) == ["20:30"]
    # The same instants given in another zone give the same answer.
    assert hhmms(slots_for(northridge, "today", at("2026-11-18T01:00:00+00:00"))) == ["20:30"]


def test_strict_after_compares_instants_across_a_fall_fold():
    denver = court("northridge-park")
    test_court = with_slots(denver, sun=["01:30", "02:00"])
    # 08:15 UTC is the second 01:15 in Denver (fold=1, MST); 01:30 resolves
    # to the first occurrence (07:30 UTC), which is already past.
    instant = datetime(2026, 11, 1, 8, 15, tzinfo=UTC).astimezone(ZoneInfo("America/Denver"))
    assert instant.fold == 1 and instant.hour == 1 and instant.minute == 15
    assert hhmms(slots_for(test_court, "today", instant)) == ["02:00"]


def test_earliest_slot_compares_utc_instants():
    denver = with_slots(court("northridge-park"), sun=["01:30"])
    la = replace(with_slots(court("ocean-park"), sun=["00:45"]), id="la-court")
    instant = datetime(2026, 11, 1, 6, 0, tzinfo=UTC)
    # 01:30 MDT is 07:30 UTC; 00:45 PDT is 07:45 UTC. Wall times would
    # pick Los Angeles; instants pick Denver.
    assert next_open_for_city([la, denver], instant) == NextOpen(
        "northridge-park", "Northridge Park", "2026-11-01T01:30:00-06:00"
    )


# The comp-clock state


def test_comp_clock_open_state(comp_instant):
    state = {c.id: open_now(c, comp_instant) for c in get_courts()}
    assert state == {
        "northridge-park": True,
        "redstone-park": True,
        "ocean-park": True,
        "memorial-park": True,
        "pier-a-park": True,
        "church-square-park": False,
    }
    redstone = court("redstone-park")
    assert slots_for(redstone, "today", comp_instant) == []
    assert status(redstone, "today", comp_instant) == Status(False, "Open until 7 pm", None)


# Every status branch


def test_status_closure(comp_instant):
    assert status(court("memorial-park"), "sat", comp_instant) == Status(
        True, "Closed Saturday for resurfacing", "resurfacing"
    )


def test_status_closed_now(comp_instant):
    assert status(court("church-square-park"), "today", comp_instant) == Status(
        True, "Closed now · opens 7 am", None
    )


def test_status_open_until(comp_instant):
    assert status(court("northridge-park"), "today", comp_instant) == Status(
        False, "Open until 10 pm", None
    )


def test_status_before_opening_still_lists_slots():
    northridge = court("northridge-park")
    early = at("2026-11-18T06:30:00-07:00")
    assert status(northridge, "today", early) == Status(False, "Closed now · opens 7 am", None)
    assert open_now(northridge, early) is False
    assert hhmms(slots_for(northridge, "today", early)) == ["07:30", "17:00"]


def test_status_other_days(comp_instant):
    assert status(court("northridge-park"), "tomorrow", comp_instant) == Status(
        False, "Open 7 am to 10 pm", None
    )
    assert status(court("redstone-park"), "sat", comp_instant) == Status(
        False, "Open 7 am to 7 pm", None
    )


def test_open_now_boundaries():
    redstone = court("redstone-park")
    assert open_now(redstone, at("2026-11-17T06:59:59-07:00")) is False
    assert open_now(redstone, at("2026-11-17T07:00:00-07:00")) is True
    assert open_now(redstone, at("2026-11-17T18:59:59-07:00")) is True
    assert open_now(redstone, at("2026-11-17T19:00:00-07:00")) is False
    church = court("church-square-park")
    assert status(church, "today", at("2026-11-17T18:59:59-05:00")).closed is False
    assert status(church, "today", at("2026-11-17T19:00:00-05:00")).closed is True


# The next open slot


def test_next_open_comp_values(comp_instant):
    assert next_open_for_city(city("CO"), comp_instant) == NextOpen(
        "northridge-park", "Northridge Park", "2026-11-17T18:00:00-07:00"
    )
    assert next_open_for_city(city("CA"), comp_instant) == NextOpen(
        "ocean-park", "Ocean Park", "2026-11-17T17:00:00-08:00"
    )
    assert next_open_for_city(city("NJ"), comp_instant) == NextOpen(
        "pier-a-park", "Pier A Park", "2026-11-17T20:30:00-05:00"
    )


def test_next_open_skips_a_closure_day():
    memorial = court("memorial-park")
    friday_late = at("2026-11-20T21:30:00-08:00")  # after Friday's 21:00 slot
    assert next_open_for_city([memorial], friday_late) == NextOpen(
        "memorial-park", "Memorial Park", "2026-11-22T11:00:00-08:00"
    )


def test_next_open_ties_go_to_file_order(comp_instant):
    first = replace(court("northridge-park"), id="first", name="First")
    second = replace(court("northridge-park"), id="second", name="Second")
    assert next_open_for_city([first, second], comp_instant).court_id == "first"
    assert next_open_for_city([second, first], comp_instant).court_id == "second"


def test_next_open_looks_seven_days_ahead():
    base = court("northridge-park")
    tuesday_late = at("2026-11-17T21:00:00-07:00")
    weekly = with_slots(base, tue=["09:00"])
    # Day 7 (the next Tuesday) is included.
    assert next_open_for_city([weekly], tuesday_late).time == "2026-11-24T09:00:00-07:00"
    closed_day_seven = with_slots(base, [Closure("2026-11-24", "repairs")], tue=["09:00"])
    assert next_open_for_city([closed_day_seven], tuesday_late) is None
    assert next_open_for_city([with_slots(base)], tuesday_late) is None
