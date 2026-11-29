import copy
import dataclasses
import json
import os
import subprocess
import sys
import threading

import pytest
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import SystemCheckError

from pages import checks, courts
from pages.schedule import Hours

SHIPPED = settings.BASE_DIR / "data" / "courts.json"
FILE_ORDER = [
    "northridge-park", "redstone-park", "ocean-park",
    "memorial-park", "pier-a-park", "church-square-park",
]  # fmt: skip


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    """Point the loader at a temporary file written from a (mutated) copy."""
    path = tmp_path / "courts.json"
    monkeypatch.setattr(courts, "court_data_path", lambda: path)

    def write(data=None, raw=None):
        if raw is not None:
            path.write_bytes(raw)
        else:
            path.write_text(json.dumps(data), encoding="utf-8")
        courts._load_court_data.cache_clear()
        return path

    return write


def shipped():
    return json.loads(SHIPPED.read_text(encoding="utf-8"))


def test_courts_in_file_order():
    loaded = courts.get_courts()
    assert [c.id for c in loaded] == FILE_ORDER
    northridge = loaded[0]
    assert (northridge.timezone, northridge.lat, northridge.lon) == ("America/Denver", 39.548, -104.969)
    assert northridge.slots["tue"] == ("09:00", "18:00", "20:30")
    assert loaded[3].closures[0].date == "2026-11-21"


def test_opening_hours_are_validated_and_attached():
    assert dict(courts.OPENING_HOURS) == {
        "withLights": Hours("07:00", "22:00"),
        "withoutLights": Hours("07:00", "19:00"),
    }
    by_id = {c.id: c for c in courts.get_courts()}
    assert by_id["northridge-park"].hours == Hours("07:00", "22:00")
    assert by_id["redstone-park"].hours == Hours("07:00", "19:00")
    with pytest.raises(TypeError):
        courts.OPENING_HOURS["withLights"] = Hours("06:00", "23:00")


def test_loaded_once_per_process(catalog, monkeypatch):
    path = catalog(shipped())
    reads = []
    original = type(path).read_bytes

    def counting(self):
        reads.append(self)
        return original(self)

    monkeypatch.setattr(type(path), "read_bytes", counting)
    results = []
    threads = [threading.Thread(target=lambda: results.append(courts.get_courts()))
               for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    courts.get_courts()
    assert len(reads) == 1
    assert all([c.id for c in r] == FILE_ORDER for r in results)


def test_callers_cannot_mutate_the_cached_catalog():
    first = courts.get_courts()
    first.pop()
    first.reverse()
    assert [c.id for c in courts.get_courts()] == FILE_ORDER
    northridge = courts.get_courts()[0]
    with pytest.raises(dataclasses.FrozenInstanceError):
        northridge.name = "Elsewhere"
    with pytest.raises(TypeError):
        northridge.slots["mon"] = ("09:00",)


def test_import_does_not_load_the_file():
    # A fresh process: app setup, the URL configuration and the checks module
    # are imported, but nothing has asked for the courts yet.
    script = (
        "import django; django.setup(); "
        "import rally.urls, pages.checks, pages.api, pages.courts as c; "
        "print(c._load_court_data.cache_info().currsize)"
    )
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "rally.settings"}
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=settings.BASE_DIR, env=env,
        capture_output=True, text=True, timeout=60, check=True,
    )
    assert result.stdout.strip() == "0"


def test_shipped_catalog_passes_the_system_check():
    assert checks.check_court_data() == []


def mutate(change):
    data = copy.deepcopy(shipped())
    change(data)
    return data


MALFORMED = {
    "missing name": lambda d: d["courts"][0].pop("name"),
    "empty city": lambda d: d["courts"][0].update(city=""),
    "unknown state": lambda d: d["courts"][0].update(state="TX"),
    "unknown zone": lambda d: d["courts"][0].update(timezone="America/Nowhere"),
    "lower-case zone typo": lambda d: d["courts"][0].update(timezone="america/denver"),
    "latitude out of range": lambda d: d["courts"][0].update(lat=91),
    "longitude not a number": lambda d: d["courts"][0].update(lon="-104.9"),
    "latitude NaN": lambda d: d["courts"][0].update(lat=float("nan")),
    "court count zero": lambda d: d["courts"][0].update(courts=0),
    "court count boolean": lambda d: d["courts"][0].update(courts=True),
    "lights not boolean": lambda d: d["courts"][0].update(lights="yes"),
    "missing weekday": lambda d: d["courts"][0]["slots"].pop("sun"),
    "extra weekday": lambda d: d["courts"][0]["slots"].update(hol=[]),
    "slot not HH:MM": lambda d: d["courts"][0]["slots"].update(mon=["8:00"]),
    "slot before opening": lambda d: d["courts"][0]["slots"].update(mon=["06:59"]),
    "slot at lights close": lambda d: d["courts"][0]["slots"].update(mon=["22:00"]),
    "slot at no-lights close": lambda d: d["courts"][1]["slots"].update(mon=["19:00"]),
    "duplicate slot": lambda d: d["courts"][0]["slots"].update(mon=["08:00", "08:00"]),
    "closure date invalid": lambda d: d["courts"][3]["closures"][0].update(date="2026-02-30"),
    "closure without reason": lambda d: d["courts"][3]["closures"][0].pop("reason"),
    "duplicate closure date": lambda d: d["courts"][3]["closures"].append(
        {"date": "2026-11-21", "reason": "again"}
    ),
    "duplicate id": lambda d: d["courts"][1].update(id="northridge-park"),
    "missing state": lambda d: d.update(courts=[c for c in d["courts"] if c["state"] != "NJ"]),
    "split city": lambda d: d["courts"][1].update(city="Littleton"),
    "wrong opening hours": lambda d: d["openingHours"]["withLights"].update(close="23:00"),
    "missing opening hours": lambda d: d.pop("openingHours"),
    "courts not a list": lambda d: d.update(courts={}),
}


@pytest.mark.parametrize("case", sorted(MALFORMED))
def test_malformed_catalog_fails_loader_and_check(catalog, case):
    catalog(mutate(MALFORMED[case]))
    with pytest.raises(ImproperlyConfigured):
        courts.get_courts()
    errors = checks.check_court_data()
    assert [error.id for error in errors] == ["pages.E002"]
    assert "courts.json" in errors[0].msg


def test_slot_starts_at_opening_and_before_close_are_accepted(catalog):
    catalog(mutate(lambda d: (
        d["courts"][0]["slots"].update(mon=["07:00", "21:59"]),
        d["courts"][1]["slots"].update(mon=["07:00", "18:59"]),
    )))
    loaded = courts.get_courts()
    assert loaded[0].slots["mon"] == ("07:00", "21:59")
    assert loaded[1].slots["mon"] == ("07:00", "18:59")


def test_unreadable_files(catalog, tmp_path):
    catalog(raw=b"{not json")
    with pytest.raises(ImproperlyConfigured, match="not valid JSON") as excinfo:
        courts.get_courts()
    assert isinstance(excinfo.value.__cause__, json.JSONDecodeError)
    catalog(raw=b"\xff\xfe\x00")
    with pytest.raises(ImproperlyConfigured, match="UTF-8"):
        courts.get_courts()
    catalog(raw=b"[]")
    with pytest.raises(ImproperlyConfigured, match="root"):
        courts.get_courts()


def test_missing_file(monkeypatch, tmp_path):
    monkeypatch.setattr(courts, "court_data_path", lambda: tmp_path / "absent.json")
    courts._load_court_data.cache_clear()
    with pytest.raises(ImproperlyConfigured, match="Cannot read") as excinfo:
        courts.get_courts()
    assert isinstance(excinfo.value.__cause__, OSError)


def test_manage_py_check_fails_on_a_malformed_catalog(catalog):
    catalog(mutate(MALFORMED["unknown zone"]))
    with pytest.raises(SystemCheckError, match="pages.E002"):
        call_command("check")


def test_rally_now_check_is_preserved(settings):
    settings.RALLY_NOW = "2026-11-17T17:40"
    assert [error.id for error in checks.check_rally_now()] == ["pages.E001"]
