"""Waitlist: model, migration, form, join() and the server-rendered section."""

import logging
import re
import threading
from datetime import datetime
from pathlib import Path

import pytest
from django.db import IntegrityError, OperationalError, connection, connections
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.urls import reverse

from pages import content, formatting, waitlist
from pages.models import WaitlistSignup
from pages.sections import waitlist as section

# The test database is test-results/test_rally.db (rally/settings.py). That
# directory is git-ignored, so a fresh checkout (CI) lacks it and SQLite cannot
# create the file. Create it at import, before pytest-django builds the database.
(Path(__file__).resolve().parents[2] / "test-results").mkdir(exist_ok=True)

COMP_NOW = "2026-11-17T17:40:00-07:00"
T1 = datetime.fromisoformat(COMP_NOW)
T2 = datetime.fromisoformat("2026-11-20T09:00:00-07:00")


def copy():
    return content.get_content()["waitlist"]


def valid(**overrides):
    data = {"email": "sam@example.com", "city": "highlands-ranch", "level": "mid"}
    data.update(overrides)
    return data


def panel(response):
    page = response.content.decode()
    match = re.search(r'<div id="waitlist-panel".*?</section>', page, re.S)
    assert match, "waitlist panel missing"
    return match.group(0)


@pytest.fixture
def comp_clock(settings):
    settings.RALLY_NOW = COMP_NOW


# The migration and schema


@pytest.mark.django_db
def test_migration_plan_is_empty_and_table_exists():
    executor = MigrationExecutor(connection)
    targets = [key for key in executor.loader.graph.leaf_nodes() if key[0] == "pages"]
    assert targets == [("pages", "0001_waitlist")]
    assert executor.migration_plan(targets) == []
    assert "waitlist" in connection.introspection.table_names()


@pytest.mark.django_db
def test_migration_schema_constraints_and_index():
    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, "waitlist")
    unique = [c for c in constraints.values() if c["unique"] and c["columns"] == ["email"]]
    assert unique
    assert constraints["waitlist_city"]["index"]
    assert constraints["waitlist_city"]["columns"] == ["city"]
    with connection.cursor() as cursor:
        cursor.execute("SELECT sql FROM sqlite_master WHERE name = 'waitlist'")
        ddl = cursor.fetchone()[0]
    assert "waitlist_city_allowed" in ddl and "waitlist_level_allowed" in ddl


@pytest.mark.django_db
@pytest.mark.parametrize("field, value", [("city", "paris"), ("level", "expert")])
def test_check_constraints_reject_values_outside_the_allow_lists(field, value):
    row = {"email": "sam@example.com", "city": "hoboken", "level": "pro", "created_at": T1}
    row[field] = value
    with pytest.raises(IntegrityError):
        WaitlistSignup.objects.create(**row)


# The form


def test_form_accepts_the_contract_values():
    for city in waitlist.CITIES:
        for level in waitlist.LEVELS:
            assert waitlist.WaitlistForm(valid(city=city, level=level)).is_valid()


@pytest.mark.parametrize(
    "data, field, key",
    [
        (valid(email="sam@"), "email", "email"),
        (valid(email=""), "email", "email"),
        ({"city": "hoboken", "level": "new"}, "email", "email"),
        (valid(email="a" * 250 + "@example.com"), "email", "email"),
        (valid(email="sam\x00@example.com"), "email", "email"),
        (valid(city="paris"), "city", "city"),
        (valid(city=""), "city", "city"),
        ({"email": "sam@example.com", "level": "new"}, "city", "city"),
        (valid(level="expert"), "level", "level"),
        ({"email": "sam@example.com", "city": "hoboken"}, "level", "level"),
    ],
)
def test_form_rejects_bad_input_with_content_copy(data, field, key):
    form = waitlist.WaitlistForm(data)
    assert not form.is_valid()
    assert set(form.errors[field]) == {copy()["errors"][key]}


def test_form_labels_come_from_content():
    form = waitlist.WaitlistForm()
    assert form.fields["city"].choices == [(c, copy()["cities"][c]) for c in waitlist.CITIES]
    assert form.fields["level"].choices == [(lv, copy()["levels"][lv]) for lv in waitlist.LEVELS]


def test_city_time_zones():
    assert waitlist.CITY_TIME_ZONE == {
        "highlands-ranch": "America/Denver",
        "santa-monica": "America/Los_Angeles",
        "hoboken": "America/New_York",
    }


# join()


@pytest.mark.django_db
def test_place_counts_per_city():
    assert waitlist.join("a@example.com", "highlands-ranch", "new", T1) == waitlist.Joined(
        "highlands-ranch", 1
    )
    assert waitlist.join("b@example.com", "highlands-ranch", "mid", T1) == waitlist.Joined(
        "highlands-ranch", 2
    )
    assert waitlist.join("c@example.com", "santa-monica", "pro", T1) == waitlist.Joined(
        "santa-monica", 1
    )


@pytest.mark.django_db
def test_duplicate_returns_the_stored_row_unchanged():
    first = waitlist.join("sam@example.com", "highlands-ranch", "new", T1)
    assert first == waitlist.Joined("highlands-ranch", 1)
    for variant in ("SAM@Example.com", "  sam@example.com  ", " Sam@EXAMPLE.com"):
        outcome = waitlist.join(variant, "hoboken", "pro", T2)
        assert outcome == waitlist.Duplicate("highlands-ranch", T1)
    row = WaitlistSignup.objects.get()
    assert (row.email, row.city, row.level, row.created_at) == (
        "sam@example.com",
        "highlands-ranch",
        "new",
        T1,
    )


@pytest.mark.django_db
def test_join_reraises_integrity_errors_that_are_not_duplicates():
    with pytest.raises(IntegrityError):
        waitlist.join("sam@example.com", "paris", "new", T1)
    assert WaitlistSignup.objects.count() == 0


@pytest.mark.django_db
def test_join_stores_the_callers_instant():
    waitlist.join("sam@example.com", "hoboken", "new", T2)
    assert WaitlistSignup.objects.get().created_at == T2


def test_duplicate_date_formats_in_the_stored_city():
    assert formatting.date(T1, waitlist.CITY_TIME_ZONE["highlands-ranch"]) == "17 Nov"


@pytest.mark.django_db
def test_join_sends_no_mail(mailoutbox):
    waitlist.join("sam@example.com", "hoboken", "new", T1)
    waitlist.join("sam@example.com", "hoboken", "new", T1)
    assert mailoutbox == []


@pytest.mark.django_db(transaction=True)
def test_concurrency_twenty_simultaneous_joins_store_one_row():
    threads_count = 20
    barrier = threading.Barrier(threads_count)
    results, errors = [], []
    lock = threading.Lock()

    def worker():
        try:
            barrier.wait(timeout=10)
            outcome = waitlist.join("race@example.com", "highlands-ranch", "new", T1)
            with lock:
                results.append(outcome)
        except Exception as exc:  # recorded and asserted below
            with lock:
                errors.append(type(exc).__name__)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=worker) for _ in range(threads_count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == []
    assert len(results) == threads_count
    joined = [r for r in results if isinstance(r, waitlist.Joined)]
    duplicates = [r for r in results if isinstance(r, waitlist.Duplicate)]
    assert joined == [waitlist.Joined("highlands-ranch", 1)]
    assert len(duplicates) == threads_count - 1
    assert all(d == waitlist.Duplicate("highlands-ranch", T1) for d in duplicates)
    assert WaitlistSignup.objects.filter(email="race@example.com").count() == 1


# The section, through the page


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["get", "head"])
def test_idle_state(client, method):
    context = section.section_context(getattr(client, method)(reverse("home")).wsgi_request)
    assert context["state"] == "idle"
    assert not context["form"].is_bound


@pytest.mark.django_db
def test_idle_form_defaults_and_contract(client):
    html = panel(client.get(reverse("home")))
    assert '<form class="waitlist-form" method="post" action="/#waitlist" novalidate' in html
    assert 'name="csrfmiddlewaretoken"' in html
    assert re.search(r'<input[^>]*type="email"[^>]*name="email"[^>]*autocomplete="email"', html)
    assert '<label class="waitlist-form__label" for="waitlist-email">' in html
    assert '<label class="waitlist-form__label" for="waitlist-city">' in html
    assert '<option value="highlands-ranch" selected>' in html
    assert '<option value=""' not in html
    assert re.search(r'name="level"[^>]*value="new" checked', html)
    assert 'role="status"' in html and 'aria-live="polite"' in html
    assert f'data-submitting="{copy()["submitting"]}"' in html
    assert "aria-invalid" not in html


@pytest.mark.django_db
def test_csrf_is_enforced():
    strict = Client(enforce_csrf_checks=True)
    assert strict.post(reverse("home"), valid()).status_code == 403
    page = strict.get(reverse("home")).content.decode()
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page).group(1)
    response = strict.post(reverse("home"), {**valid(), "csrfmiddlewaretoken": token})
    assert response.status_code == 200
    assert WaitlistSignup.objects.count() == 1


@pytest.mark.django_db
def test_native_post_success(client, comp_clock):
    html = panel(client.post(reverse("home"), valid()))
    assert 'data-state="joined"' in html
    assert "You&#x27;re #1 for Highlands Ranch, CO." in html
    assert "We&#x27;ll email sam@example.com when your courts open." in html
    assert re.search(r'<a class="button button--court[^"]*" href="#courts">', html)
    assert copy()["success"]["cta"] in html
    assert '<span class="badge badge--success">' in html
    assert WaitlistSignup.objects.get().created_at == T1


@pytest.mark.django_db
def test_native_post_duplicate_uses_the_stored_city_and_date(client, comp_clock, settings):
    client.post(reverse("home"), valid())
    settings.RALLY_NOW = "2026-11-25T10:00:00-07:00"
    html = panel(client.post(reverse("home"), valid(email=" SAM@example.com", city="hoboken")))
    assert 'data-state="duplicate"' in html
    assert '<span class="badge badge--duplicate">' in html
    assert "You&#x27;re already on the list." in html
    assert "sam@example.com joined the Highlands Ranch, CO list on 17 Nov." in html


@pytest.mark.django_db
def test_duplicate_date_crosses_midnight_in_the_stored_city(client, settings):
    # 05:30Z on 18 Nov is 00:30 in Hoboken (18 Nov) but 22:30 in Denver (17 Nov).
    settings.RALLY_NOW = "2026-11-18T05:30:00Z"
    client.post(reverse("home"), valid(email="nj@example.com", city="hoboken"))
    client.post(reverse("home"), valid(email="co@example.com", city="highlands-ranch"))
    nj = panel(client.post(reverse("home"), valid(email="nj@example.com")))
    co = panel(client.post(reverse("home"), valid(email="co@example.com", city="hoboken")))
    assert "Hoboken, NJ list on 18 Nov." in nj
    assert "Highlands Ranch, CO list on 17 Nov." in co


@pytest.mark.django_db
def test_bad_email_keeps_input_and_links_the_error(client):
    html = panel(client.post(reverse("home"), valid(email="sam@")))
    assert 'data-state="error"' in html
    field = re.search(r'<input[^>]*id="waitlist-email"[^>]*>', html).group(0)
    assert 'value="sam@"' in field
    assert 'aria-invalid="true"' in field
    assert 'aria-describedby="waitlist-email-error"' in field
    assert f'<p class="waitlist-form__error" id="waitlist-email-error">{copy()["errors"]["email"]}</p>' in html
    # The other fields keep the visitor's choices and are not marked invalid.
    assert '<option value="highlands-ranch" selected>' in html
    assert re.search(r'value="mid" checked', html)
    assert 'id="waitlist-city-error"' not in html
    assert WaitlistSignup.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize("city", [None, "", "paris"])
def test_missing_or_unknown_city_selects_the_empty_option(client, city):
    data = valid()
    if city is None:
        del data["city"]
    else:
        data["city"] = city
    html = panel(client.post(reverse("home"), data))
    assert f'<option value="" selected>{copy()["fields"]["city"]}</option>' in html
    select = re.search(r'<select[^>]*id="waitlist-city"[^>]*>', html).group(0)
    assert 'aria-invalid="true"' in select
    assert 'aria-describedby="waitlist-city-error"' in select
    assert f'id="waitlist-city-error">{copy()["errors"]["city"]}</p>' in html
    assert re.search(r'<option value="highlands-ranch">', html)


@pytest.mark.django_db
@pytest.mark.parametrize("level", [None, "expert"])
def test_missing_or_unknown_level_is_rejected_on_the_server(client, level):
    data = valid()
    if level is None:
        del data["level"]
    else:
        data["level"] = level
    html = panel(client.post(reverse("home"), data))
    assert f'id="waitlist-level-error">{copy()["errors"]["level"]}</p>' in html
    radios = re.findall(r'<input class="segmented__input"[^>]*>', html)
    assert len(radios) == 3
    assert all('aria-invalid="true"' in r and 'aria-describedby="waitlist-level-error"' in r for r in radios)
    assert not any(" checked" in r for r in radios)
    assert '<fieldset class="segmented" aria-describedby="waitlist-level-error">' in html
    assert WaitlistSignup.objects.count() == 0


@pytest.mark.django_db
def test_database_failure_renders_a_retryable_form_and_logs_nothing_private(
    client, monkeypatch, caplog
):
    def broken_join(*args, **kwargs):
        raise OperationalError("database is locked: sam@example.com params=('sam@example.com',)")

    monkeypatch.setattr(section.waitlist, "join", broken_join)
    caplog.set_level(logging.DEBUG)
    html = panel(client.post(reverse("home"), valid()))
    assert 'data-state="error"' in html
    server_error = re.search(r'<p class="waitlist-form__error waitlist-form__server-error"[^>]*>', html).group(0)
    assert "hidden" not in server_error
    assert copy()["errors"]["server"] in html
    assert 'value="sam@example.com"' in html
    assert "aria-invalid" not in html
    messages = " ".join(record.getMessage() for record in caplog.records)
    assert "waitlist join failed (OperationalError)" in messages
    assert "sam@example.com" not in messages
    assert "locked" not in messages and "params" not in messages
    assert all(record.exc_info is None for record in caplog.records)


@pytest.mark.django_db
def test_result_values_are_escaped(client):
    html = panel(client.post(reverse("home"), valid(email="o'brien&co@example.com")))
    assert "o&#x27;brien&amp;co@example.com" in html
    assert "o'brien&co@example.com" not in html


@pytest.mark.django_db
def test_only_the_submitter_sees_their_email(client):
    client.post(reverse("home"), valid(email="private@example.com"))
    assert "private@example.com" not in Client().get(reverse("home")).content.decode()
    assert "private@example.com" not in client.get(reverse("home")).content.decode()


@pytest.mark.django_db
def test_section_posts_send_no_mail(client, mailoutbox):
    client.post(reverse("home"), valid())
    client.post(reverse("home"), valid())
    assert mailoutbox == []


def test_waitlist_modules_never_log_or_print_submitted_data():
    from pathlib import Path

    from django.conf import settings

    base = Path(settings.BASE_DIR)
    for name in ("pages/waitlist.py", "pages/sections/waitlist.py", "pages/models.py"):
        source = (base / name).read_text(encoding="utf-8")
        assert "print(" not in source
        assert "send_mail" not in source and "EmailMessage" not in source
        for call in re.findall(r"(?:logger|logging)\.\w+\((.*)\)", source):
            assert "email" not in call and "POST" not in call and "data" not in call
            assert "exc)" not in call.replace("type(exc)", "")
