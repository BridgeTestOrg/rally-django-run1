"""The playability verdict for one forecast hour (pure)."""

from typing import Literal

Verdict = Literal["playable", "breezy", "not_today"]


def verdict(temp_f: int, wind_mph: int, rain_pct: int) -> Verdict:
    """Classify a forecast hour.

    ``not_today`` when wind is 18 mph or more, rain is 60% or more, or it is
    under 40 °F; otherwise ``playable`` when wind is under 12 mph and rain is
    under 30%; otherwise ``breezy``.
    """
    if wind_mph >= 18 or rain_pct >= 60 or temp_f < 40:
        return "not_today"
    if wind_mph < 12 and rain_pct < 30:
        return "playable"
    return "breezy"
