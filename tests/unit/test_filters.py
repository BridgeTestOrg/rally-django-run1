from datetime import datetime

import pytest
from django.http import QueryDict

from pages.courts import courts_api, query_courts
from pages.filters import Filters, in_time_bucket, parse_filters

API_KEYS = {
    "id", "name", "city", "state", "timezone", "courts", "lights", "parking",
    "openNow", "status", "closedReason", "slots",
}  # fmt: skip
ALL_IDS = [
    "northridge-park", "redstone-park", "ocean-park",
    "memorial-park", "pier-a-park", "church-square-park",
]  # fmt: skip


# parse_filters


def test_defaults():
    assert parse_filters({}) == Filters("all", "today", "any", False, False)
    assert parse_filters(QueryDict("")) == Filters()


def test_valid_values_from_a_query_string():
    parsed = parse_filters(QueryDict("state=CO&day=tomorrow&time=eve&lights=1&parking=1"))
    assert parsed == Filters("CO", "tomorrow", "eve", True, True)


@pytest.mark.parametrize(
    "query",
    [
        "state=co", "state=TX", "day=Sat", "day=saturday", "time=morning",
        "time=", "lights=true", "lights=2", "lights=on", "parking=yes", "parking=",
    ],
)  # fmt: skip
def test_invalid_values_fall_back_to_defaults(query):
    assert parse_filters(QueryDict(query)) == Filters()


def test_repeated_keys_use_the_first_value():
    assert parse_filters(QueryDict("state=CA&state=NJ")).state == "CA"
    assert parse_filters(QueryDict("state=bad&state=CA")).state == "all"
    assert parse_filters(QueryDict("lights=1&lights=0")).lights is True
    assert parse_filters(QueryDict("lights=0&lights=1")).lights is False


def test_plain_dict_values_are_never_coerced():
    assert parse_filters({"state": "NJ", "lights": "1"}) == Filters(state="NJ", lights=True)
    assert parse_filters({"lights": 1, "parking": True, "state": ["CO"]}) == Filters()


@pytest.mark.parametrize(
    "hhmm, bucket, expected",
    [
        ("11:59", "am", True), ("12:00", "am", False),
        ("12:00", "pm", True), ("16:59", "pm", True), ("17:00", "pm", False),
        ("11:59", "pm", False), ("16:59", "eve", False), ("17:00", "eve", True),
        ("07:00", "any", True), ("21:30", "any", True),
    ],
)  # fmt: skip
def test_time_bucket_edges(hhmm, bucket, expected):
    assert in_time_bucket(hhmm, bucket) is expected


def test_unknown_time_bucket_is_an_error():
    with pytest.raises(ValueError):
        in_time_bucket("08:00", "night")


# query_courts (the finder)


def rows(query):
    return [(row.id, row.closed, [slot.hhmm for slot in row.slots]) for row in query.rows]


def test_finder_today_at_comp_time(comp_instant):
    result = query_courts(Filters(), comp_instant)
    assert rows(result) == [
        ("northridge-park", False, ["18:00", "20:30"]),
        ("ocean-park", False, ["17:00", "19:30"]),
        ("memorial-park", False, ["18:00"]),
        ("pier-a-park", False, ["20:30"]),
        ("church-square-park", True, []),  # closed now, kept
    ]  # redstone-park has no slot left today and is dropped
    assert result.count == 4
    church = result.rows[-1]
    assert church.status_text == "Closed now · opens 7 am"
    assert church.closed_reason is None


def test_finder_co_tomorrow(comp_instant):
    result = query_courts(parse_filters(QueryDict("state=CO&day=tomorrow")), comp_instant)
    assert rows(result) == [
        ("northridge-park", False, ["07:30", "17:00"]),
        ("redstone-park", False, ["08:00", "10:30", "15:00"]),
    ]
    assert result.count == 2
    assert [row.status_text for row in result.rows] == ["Open 7 am to 10 pm", "Open 7 am to 7 pm"]


def test_finder_saturday_keeps_the_closure_row(comp_instant):
    result = query_courts(parse_filters({"day": "sat"}), comp_instant)
    assert rows(result) == [
        ("northridge-park", False, ["09:00", "14:00"]),
        ("redstone-park", False, ["08:00", "11:00"]),
        ("ocean-park", False, ["10:00", "16:00"]),
        ("memorial-park", True, []),
        ("pier-a-park", False, ["09:30", "13:00", "17:00"]),
        ("church-square-park", False, ["10:00"]),
    ]
    assert result.count == 5
    memorial = result.rows[3]
    assert memorial.status_text == "Closed Saturday for resurfacing"
    assert memorial.closed_reason == "resurfacing"
    assert memorial.time_zone == "America/Los_Angeles"


def test_finder_drops_courts_with_no_slot_in_the_bucket(comp_instant):
    result = query_courts(parse_filters({"time": "am"}), comp_instant)
    assert rows(result) == [("church-square-park", True, [])]
    assert result.count == 0


def test_finder_must_haves(comp_instant):
    result = query_courts(parse_filters({"lights": "1", "parking": "1", "day": "tomorrow"}),
                          comp_instant)
    assert [row.id for row in result.rows] == ["northridge-park", "memorial-park"]
    assert all(row.lights and row.parking for row in result.rows)


# courts_api


def test_api_lists_every_court_at_comp_time(comp_instant):
    entries = courts_api(Filters(), comp_instant)
    assert [entry["id"] for entry in entries] == ALL_IDS
    assert all(set(entry) == API_KEYS for entry in entries)
    assert all(set(entry["slots"]) == {"today", "tomorrow", "sat"} for entry in entries)
    by_id = {entry["id"]: entry for entry in entries}
    assert by_id["northridge-park"]["status"] == "Open until 10 pm"
    assert by_id["northridge-park"]["slots"]["today"] == ["18:00", "20:30"]
    assert by_id["redstone-park"]["openNow"] is True
    assert by_id["redstone-park"]["status"] == "Open until 7 pm"
    assert by_id["redstone-park"]["slots"]["today"] == []
    church = by_id["church-square-park"]
    assert (church["openNow"], church["status"], church["slots"]["today"]) == (
        False, "Closed now · opens 7 am", [],
    )  # fmt: skip
    assert church["slots"]["tomorrow"] == ["08:00", "11:30"]  # not suppressed
    assert all(by_id[i]["openNow"] for i in ALL_IDS if i != "church-square-park")
    assert by_id["memorial-park"]["slots"]["sat"] == []
    assert all(entry["closedReason"] is None for entry in entries)


def test_api_state_filter(comp_instant):
    entries = courts_api(parse_filters({"state": "CA"}), comp_instant)
    assert [entry["id"] for entry in entries] == ["ocean-park", "memorial-park"]
    assert entries[1]["slots"]["sat"] == []


def test_api_ignores_day(comp_instant):
    assert courts_api(parse_filters({"day": "sat"}), comp_instant) == courts_api(
        Filters(), comp_instant
    )


def test_api_time_narrows_every_list(comp_instant):
    entries = courts_api(parse_filters({"time": "eve"}), comp_instant)
    assert [entry["id"] for entry in entries] == ALL_IDS
    for entry in entries:
        for starts in entry["slots"].values():
            assert all(start >= "17:00" for start in starts)
    assert entries[0]["slots"] == {"today": ["18:00", "20:30"], "tomorrow": ["17:00"], "sat": []}


def test_api_closure_reason_today():
    saturday = datetime.fromisoformat("2026-11-21T09:00:00-08:00")
    memorial = courts_api(parse_filters({"state": "CA"}), saturday)[1]
    assert memorial["openNow"] is False
    assert memorial["status"] == "Closed Saturday for resurfacing"
    assert memorial["closedReason"] == "resurfacing"
    assert memorial["slots"]["today"] == [] and memorial["slots"]["sat"] == []
