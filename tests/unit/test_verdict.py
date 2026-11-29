import pytest

from pages.verdict import verdict


@pytest.mark.parametrize(
    "temp, wind, rain, expected",
    [
        # temperature boundary 39/40
        (39, 5, 0, "not_today"),
        (40, 5, 0, "playable"),
        # wind boundaries 11/12 and 17/18
        (60, 11, 0, "playable"),
        (60, 12, 0, "breezy"),
        (60, 17, 0, "breezy"),
        (60, 18, 0, "not_today"),
        # rain boundaries 29/30 and 59/60
        (60, 5, 29, "playable"),
        (60, 5, 30, "breezy"),
        (60, 5, 59, "breezy"),
        (60, 5, 60, "not_today"),
        # the comp 04 values
        (41, 14, 10, "breezy"),
        (66, 8, 0, "playable"),
        (47, 9, 70, "not_today"),
    ],
)
def test_verdict_thresholds(temp, wind, rain, expected):
    assert verdict(temp, wind, rain) == expected


def test_not_today_takes_precedence():
    # Cold but otherwise perfect, and windy-and-wet together.
    assert verdict(30, 0, 0) == "not_today"
    assert verdict(70, 25, 90) == "not_today"
