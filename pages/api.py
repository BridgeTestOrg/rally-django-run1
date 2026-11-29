"""The JSON API: ``GET /api/courts`` and ``GET /api/conditions``.

Both answer per request (never cached by clients) and read the clock once.
Weather failures are data, not errors: ``/api/conditions`` stays HTTP 200
with the affected cities marked unavailable.
"""

from django.http import JsonResponse
from django.urls import path
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from pages.clock import now
from pages.conditions import ConditionsEntry, get_conditions
from pages.courts import courts_api
from pages.filters import parse_filters


@never_cache
@require_GET
def courts_view(request):
    return JsonResponse(courts_api(parse_filters(request.GET), now()), safe=False)


def conditions_json(entry: ConditionsEntry) -> dict:
    """The documented camelCase shape (no courtName, timeZone or checkedAt)."""
    next_open = entry.next_open
    return {
        "city": entry.city,
        "state": entry.state,
        "available": entry.available,
        "nextOpen": (
            {"courtId": next_open.court_id, "time": next_open.time} if next_open else None
        ),
        "tempF": entry.temp_f,
        "windMph": entry.wind_mph,
        "rainPct": entry.rain_pct,
        "verdict": entry.verdict,
        "updatedAt": entry.updated_at,
    }


@never_cache
@require_GET
def conditions_view(request):
    entries = get_conditions(now())
    return JsonResponse([conditions_json(entry) for entry in entries], safe=False)


# No trailing slashes: /api/courts and /api/conditions answer directly.
urlpatterns = [
    path("courts", courts_view, name="api-courts"),
    path("conditions", conditions_view, name="api-conditions"),
]
