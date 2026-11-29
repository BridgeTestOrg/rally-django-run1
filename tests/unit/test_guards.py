"""Architecture guards for the data, clock and network boundaries (AC-6)."""

import ast
import re
from pathlib import Path

from django.conf import settings

BASE = Path(settings.BASE_DIR)
APP_DIRS = ("pages", "rally")
PURE_MODULES = ("pages/schedule.py", "pages/filters.py", "pages/verdict.py", "pages/zoned.py")
FORBIDDEN_IN_PURE = (
    "pages.clock", "pages.weather", "pages.conditions", "pages.courts", "pages.api",
    "django.core.cache", "django.utils.timezone", "urllib", "http", "socket", "ssl",
    "requests", "concurrent", "threading", "time", "functools",
)  # fmt: skip
NETWORK_MODULES = ("urllib", "http.client", "socket", "ssl", "requests", "httpx")


def sources():
    for app in APP_DIRS:
        for path in (BASE / app).rglob("*.py"):
            if path.name == "tests.py" or "migrations" in path.parts:
                continue
            yield path.relative_to(BASE).as_posix(), path.read_text(encoding="utf-8")


def imports(text):
    names = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
            names.extend(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def matches(name, prefix):
    return name == prefix or name.startswith(prefix + ".")


def test_only_the_clock_reads_the_time():
    pattern = re.compile(r"datetime\.now\(|timezone\.now\(|date\.today\(|time\.time\(")
    offenders = [rel for rel, text in sources() if rel != "pages/clock.py" and pattern.search(text)]
    assert offenders == []


def test_only_the_court_loader_reads_the_court_file():
    pattern = re.compile(r"""["']courts\.json["']""")
    readers = [rel for rel, text in sources() if pattern.search(text)]
    assert readers == ["pages/courts.py"]


def test_only_the_weather_client_touches_the_network():
    offenders = {
        rel: [name for name in imports(text) if any(matches(name, m) for m in NETWORK_MODULES)]
        for rel, text in sources()
        if rel != "pages/weather.py"
    }
    assert {rel: names for rel, names in offenders.items() if names} == {}
    assert [rel for rel, text in sources() if "urlopen(" in text and rel != "pages/weather.py"] == []


def test_pure_modules_import_no_clock_cache_or_network():
    for rel in PURE_MODULES:
        text = (BASE / rel).read_text(encoding="utf-8")
        bad = [name for name in imports(text) if any(matches(name, f) for f in FORBIDDEN_IN_PURE)]
        assert bad == [], rel


def test_only_api_views_read_the_clock():
    readers = [
        rel for rel, text in sources()
        if any(matches(name, "pages.clock") for name in imports(text))
    ]
    # API views, checks, and section views (modules under pages/sections/) may read the clock.
    unexpected = [
        rel for rel in readers
        if rel not in ("pages/api.py", "pages/checks.py") and not rel.startswith("pages/sections/")
    ]
    assert unexpected == []
    assert "pages/api.py" in readers and "pages/checks.py" in readers
