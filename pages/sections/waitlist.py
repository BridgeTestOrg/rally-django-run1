"""The waitlist section: "Get on the court list".

GET and HEAD render the idle form. A POST to ``/`` (native, or the enhanced
in-place submit) binds the form and renders one of the error, joined or
duplicate states; the whole page is re-rendered by ``pages.views.home``.

Privacy: nothing here sends email, and the email, ``request.POST`` and
exception details never reach a logger. Deployment prerequisite: before real
addresses are collected, turn off DEBUG and any SQL-parameter or request-body
logging.
"""

import logging

from django.db import DatabaseError

from pages import clock, formatting, waitlist
from pages.content import get_content

logger = logging.getLogger(__name__)

IDLE_INITIAL = {"city": "highlands-ranch", "level": "new"}


def section_context(request) -> dict:
    """Return this section's template context."""
    if request.method != "POST":
        return {"state": "idle", "form": waitlist.WaitlistForm(initial=IDLE_INITIAL)}

    form = waitlist.WaitlistForm(request.POST)
    if not form.is_valid():
        return _error(form)

    data = form.cleaned_data
    instant = clock.now()
    try:
        outcome = waitlist.join(data["email"], data["city"], data["level"], instant)
    except DatabaseError as exc:
        # The class name only: never the message, parameters or traceback.
        logger.warning("waitlist join failed (%s)", type(exc).__name__)
        return _error(form, server_error=get_content()["waitlist"]["errors"]["server"])

    cities = get_content()["waitlist"]["cities"]
    email = data["email"].strip().lower()
    if isinstance(outcome, waitlist.Duplicate):
        return {
            "state": "duplicate",
            "email": email,
            "city_label": cities[outcome.city],
            "date": formatting.date(
                outcome.created_at, waitlist.CITY_TIME_ZONE[outcome.city]
            ),
        }
    return {
        "state": "joined",
        "email": email,
        "city_label": cities[outcome.city],
        "place": outcome.place,
    }


def _error(form, server_error=None) -> dict:
    context = {
        "state": "error",
        "form": form,
        # A missing or unknown city gets an explicit empty option, so the
        # select shows the visitor's (absent) choice instead of a default.
        "city_unset": form.data.get("city") not in waitlist.CITIES,
    }
    if server_error:
        context["server_error"] = server_error
    return context


urlpatterns = []
