from datetime import UTC, datetime, timedelta

import pytest

from pages.zoned import add_local_days, iso_with_offset, local_parts, weekday_key, zoned_instant

DENVER = "America/Denver"


def test_denver_offset_before_and_after_dst_ends():
    assert zoned_instant("2026-10-31", "18:00", DENVER).utcoffset() == timedelta(hours=-6)
    assert zoned_instant("2026-11-01", "18:00", DENVER).utcoffset() == timedelta(hours=-7)


@pytest.mark.parametrize("hhmm", ["02:00", "02:30", "02:59"])
def test_spring_forward_gap_moves_to_the_first_valid_instant(hhmm):
    result = zoned_instant("2026-03-08", hhmm, DENVER)
    assert result.astimezone(UTC) == datetime(2026, 3, 8, 9, 0, tzinfo=UTC)
    assert iso_with_offset(result, DENVER) == "2026-03-08T03:00:00-06:00"


def test_times_around_the_gap_are_unchanged():
    assert iso_with_offset(zoned_instant("2026-03-08", "01:59", DENVER), DENVER) == (
        "2026-03-08T01:59:00-07:00"
    )
    assert iso_with_offset(zoned_instant("2026-03-08", "03:00", DENVER), DENVER) == (
        "2026-03-08T03:00:00-06:00"
    )


def test_fall_back_ambiguity_uses_the_first_occurrence():
    result = zoned_instant("2026-11-01", "01:30", DENVER)
    assert result.astimezone(UTC) == datetime(2026, 11, 1, 7, 30, tzinfo=UTC)
    assert iso_with_offset(result, DENVER) == "2026-11-01T01:30:00-06:00"


def test_iso_with_offset_format():
    instant = datetime(2026, 11, 18, 1, 0, 5, 123456, tzinfo=UTC)
    assert iso_with_offset(instant, DENVER) == "2026-11-17T18:00:05-07:00"
    assert iso_with_offset(instant, "UTC") == "2026-11-18T01:00:05+00:00"
    assert not iso_with_offset(instant, "UTC").endswith("Z")


@pytest.mark.parametrize("process_zone", ["UTC", "America/New_York", "Asia/Tokyo"])
def test_local_parts_ignore_the_process_time_zone(process_tz, process_zone):
    process_tz(process_zone)
    instant = datetime.fromisoformat("2026-11-17T17:40:30-07:00")
    assert local_parts(instant, DENVER) == local_parts(instant, DENVER).__class__(
        "2026-11-17", "tue", 17 * 60 + 40, 30
    )
    la = local_parts(instant, "America/Los_Angeles")
    assert (la.date, la.weekday, la.minutes) == ("2026-11-17", "tue", 16 * 60 + 40)
    ny = local_parts(instant, "America/New_York")
    assert (ny.date, ny.weekday, ny.minutes) == ("2026-11-17", "tue", 19 * 60 + 40)
    assert local_parts(instant, "Asia/Tokyo").date == "2026-11-18"


def test_naive_instants_are_rejected():
    with pytest.raises(ValueError):
        local_parts(datetime(2026, 11, 17, 17, 40), DENVER)
    with pytest.raises(ValueError):
        iso_with_offset(datetime(2026, 11, 17, 17, 40), DENVER)


@pytest.mark.parametrize(
    "start, n, expected",
    [
        ("2026-11-17", 1, "2026-11-18"),
        ("2026-10-31", 1, "2026-11-01"),  # across the DST change
        ("2026-12-31", 1, "2027-01-01"),
        ("2028-02-28", 1, "2028-02-29"),
        ("2026-11-17", 7, "2026-11-24"),
        ("2026-11-17", 0, "2026-11-17"),
    ],
)
def test_add_local_days_is_calendar_arithmetic(start, n, expected):
    assert add_local_days(start, n) == expected


def test_weekday_key():
    assert weekday_key("2026-11-17") == "tue"
    assert weekday_key("2026-11-21") == "sat"
