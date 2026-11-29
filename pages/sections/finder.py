"""The court finder section: URL-driven filters, results and the fragment route.

The filters live in the query string. ``section_context`` parses ``request.GET``
once with ``parse_filters`` and reads the clock once, so the full page (``/``)
and the results fragment (``/finder/``) render the same rows from the same
inputs. ``build_results`` is the one place finder copy is formatted.
"""

from datetime import datetime

from django.shortcuts import render
from django.urls import path
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from pages import formatting
from pages.clock import now
from pages.content import fill, get_content
from pages.courts import query_courts
from pages.filters import DAYS, STATES, TIMES, Filters, parse_filters

# Radio groups in form order: (query key, allowed values, content.finder table).
_RADIO_GROUPS = (
    ("state", STATES, "states"),
    ("day", DAYS, "days"),
    ("time", TIMES, "times"),
)
_CHECKBOXES = ("lights", "parking")


def _copy() -> dict:
    return get_content()["finder"]


def filter_key(filters: Filters) -> str:
    """A normalized, machine-readable key for ``filters``.

    ``state``, ``day`` and ``time`` always appear, in that order, then
    ``lights=1`` and ``parking=1`` only when set. The script compares this key
    with the URL to tell whether rendered results match it.
    """
    parts = [f"{key}={getattr(filters, key)}" for key, _, _ in _RADIO_GROUPS]
    parts += [f"{key}=1" for key in _CHECKBOXES if getattr(filters, key)]
    return "&".join(parts)


def _groups(filters: Filters) -> dict:
    """Legends, ordered ``(value, label)`` options and defaults for the form."""
    copy = _copy()
    defaults = Filters()
    groups = {}
    for key, values, table in _RADIO_GROUPS:
        groups[key] = {
            "name": key,
            "legend": copy["groups"][key],
            "options": [(value, copy[table][value]) for value in values],
            "selected": getattr(filters, key),
            "default": getattr(defaults, key),
            "id_prefix": f"finder-{key}",
        }
    groups["mustHave"] = {
        "legend": copy["groups"]["mustHave"],
        "boxes": [
            {
                "name": key,
                "label": copy[key],
                "checked": getattr(filters, key),
                "id": f"finder-{key}",
            }
            for key in _CHECKBOXES
        ],
    }
    return groups


def _meta(row, copy) -> str:
    text = fill(copy["meta"], {"city": row.city, "state": row.state, "courts": row.courts})
    if row.lights:
        text += copy["metaLights"]
    if row.parking:
        text += copy["metaParking"]
    return text


def _display_row(row, copy) -> dict:
    if row.closed:
        badge_variant, badge_label, chips = "closed", copy["closedBadge"], []
    else:
        badge_variant = "open"
        badge_label = fill(copy["openCount"], {"count": len(row.slots)})
        chips = [formatting.time(slot.at, row.time_zone) for slot in row.slots]
    return {
        "id": row.id,
        "name": row.name,
        "closed": row.closed,
        "meta": _meta(row, copy),
        "status": row.status_text,
        "badge_variant": badge_variant,
        "badge_label": badge_label,
        "chips": chips,
    }


def build_results(filters: Filters, instant: datetime) -> dict:
    """Turn ``query_courts`` output into display rows and the count line.

    Rows keep the query's order and inclusion decisions. ``count`` is the
    number of open rows; ``rows`` may be non-empty when ``count`` is 0 (every
    matching court is closed), and the empty state is shown only when there
    are no rows at all.
    """
    copy = _copy()
    query = query_courts(filters, instant)
    count = query.count
    if count == 0:
        template = copy["countNone"]
    elif count == 1:
        template = copy["countOne"]
    else:
        template = copy["countMany"]
    return {
        "count": count,
        "count_line": fill(template, {"count": count, "day": copy["dayPhrases"][filters.day]}),
        "rows": [_display_row(row, copy) for row in query.rows],
        "key": filter_key(filters),
    }


def section_context(request) -> dict:
    """Return this section's template context, from ``request.GET`` only."""
    filters = parse_filters(request.GET)
    return {
        "filters": filters,
        "groups": _groups(filters),
        "results": build_results(filters, now()),
    }


@never_cache
@require_GET
def results(request):
    """The results fragment the finder script swaps in place."""
    return render(
        request,
        "pages/sections/finder.html#results",
        {"finder": section_context(request)},
    )


urlpatterns = [
    path("finder/", results, name="finder-results"),
]
