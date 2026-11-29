"""System checks for the pages app."""

from django.core import checks
from django.core.exceptions import ImproperlyConfigured

from pages.clock import now


@checks.register()
def check_rally_now(app_configs=None, **kwargs):
    """Fail ``manage.py check`` when RALLY_NOW is set but invalid."""
    try:
        now()
    except ImproperlyConfigured as exc:
        return [
            checks.Error(
                str(exc),
                hint="Unset RALLY_NOW or give it an explicit offset (Z or ±HH:MM).",
                id="pages.E001",
            )
        ]
    return []


@checks.register()
def check_court_data(app_configs=None, **kwargs):
    """Fail ``manage.py check`` when data/courts.json is missing or malformed."""
    from pages.courts import get_courts

    try:
        get_courts()
    except ImproperlyConfigured as exc:
        return [
            checks.Error(
                str(exc),
                hint="Restore data/courts.json from the brief (it is copied byte for byte).",
                id="pages.E002",
            )
        ]
    return []
