"""The waitlist domain: the form contract and an idempotent join.

This module never reads the clock (callers pass ``instant`` from
``pages.clock.now()``), never sends mail and never logs submitted data.
"""

from dataclasses import dataclass
from datetime import datetime

from django import forms
from django.db import IntegrityError, transaction

from pages.content import get_content
from pages.models import CITIES, LEVELS, WaitlistSignup

__all__ = [
    "CITIES",
    "CITY_TIME_ZONE",
    "LEVELS",
    "Duplicate",
    "Joined",
    "WaitlistForm",
    "join",
]

# Matches the courts' time zones in data/courts.json, without importing them.
CITY_TIME_ZONE = {
    "highlands-ranch": "America/Denver",
    "santa-monica": "America/Los_Angeles",
    "hoboken": "America/New_York",
}


class WaitlistForm(forms.Form):
    """The public form contract: ``email``, ``city`` and ``level``.

    Every error message comes from ``content.waitlist.errors``.
    """

    email = forms.EmailField(max_length=254)
    city = forms.ChoiceField(choices=())
    level = forms.ChoiceField(choices=())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        copy = get_content()["waitlist"]
        errors = copy["errors"]

        email = self.fields["email"]
        # Every way an email can fail (required, invalid, too long, a null
        # character) shows the one content message. Field.run_validators maps
        # each validator's error code through error_messages, so the shared
        # validator instances are never mutated.
        email.error_messages = _AllKeys(errors["email"])

        city = self.fields["city"]
        city.choices = [(value, copy["cities"][value]) for value in CITIES]
        city.error_messages = {
            "required": errors["city"],
            "invalid_choice": errors["city"],
        }

        level = self.fields["level"]
        level.choices = [(value, copy["levels"][value]) for value in LEVELS]
        level.error_messages = {
            "required": errors["level"],
            "invalid_choice": errors["level"],
        }


class _AllKeys(dict):
    """An error-message mapping that returns one message for every code."""

    def __init__(self, message):
        super().__init__()
        self._message = message

    def __getitem__(self, key):
        return self._message

    def __contains__(self, key):
        return True

    def get(self, key, default=None):
        return self._message


@dataclass(frozen=True, slots=True)
class Joined:
    """A new sign-up: ``place`` counts the city's sign-ups, including this one."""

    city: str
    place: int


@dataclass(frozen=True, slots=True)
class Duplicate:
    """The email was already on the list; values come from the stored row."""

    city: str
    created_at: datetime


def join(email: str, city: str, level: str, instant: datetime) -> Joined | Duplicate:
    """Store ``email`` once and report the outcome.

    Write first, never read-then-write: the insert runs in a savepoint inside
    one transaction, which the IMMEDIATE transaction mode opens holding
    SQLite's write lock. The UNIQUE constraint on ``email`` detects a
    duplicate, even for simultaneous requests. The place count runs in the
    same transaction as the insert. A duplicate never changes the stored row.
    """
    normalized = email.strip().lower()
    with transaction.atomic():
        try:
            with transaction.atomic():
                WaitlistSignup.objects.create(
                    email=normalized, city=city, level=level, created_at=instant
                )
        except IntegrityError:
            # The savepoint has rolled back; the outer transaction is usable.
            existing = (
                WaitlistSignup.objects.filter(email=normalized)
                .values("city", "created_at")
                .first()
            )
            if existing is None:
                # Not an email conflict (for example a CHECK failure).
                raise
            return Duplicate(city=existing["city"], created_at=existing["created_at"])
        place = WaitlistSignup.objects.filter(city=city).count()
        return Joined(city=city, place=place)
