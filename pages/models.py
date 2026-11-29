from django.db import models
from django.db.models import Q

# The form contract's allow-lists, in display order. The model owns them so the
# schema, its CHECK constraints and pages.waitlist share one definition.
CITIES = ("highlands-ranch", "santa-monica", "hoboken")
LEVELS = ("new", "mid", "pro")


class WaitlistSignup(models.Model):
    """One waitlist sign-up. Each (normalized) email is stored once."""

    email = models.EmailField(max_length=254, unique=True)
    city = models.CharField(max_length=32, choices=[(c, c) for c in CITIES])
    level = models.CharField(max_length=8, choices=[(lv, lv) for lv in LEVELS])
    # Set from pages.clock.now() by the caller; auto_now_add would bypass RALLY_NOW.
    created_at = models.DateTimeField()

    class Meta:
        db_table = "waitlist"
        constraints = [
            models.CheckConstraint(
                condition=Q(city__in=CITIES), name="waitlist_city_allowed"
            ),
            models.CheckConstraint(
                condition=Q(level__in=LEVELS), name="waitlist_level_allowed"
            ),
        ]
        indexes = [models.Index(fields=["city"], name="waitlist_city")]

    def __str__(self):
        # Never the email: model reprs can reach logs.
        return f"WaitlistSignup #{self.pk} ({self.city})"
