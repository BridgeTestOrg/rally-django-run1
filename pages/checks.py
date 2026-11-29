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
