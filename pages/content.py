"""The page copy, loaded from content/rally.json.

The JSON file is the single source of every visible string, label and piece of
metadata. Callers must treat the returned mapping as read-only.
"""

import json
import re
import threading

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

_lock = threading.Lock()
_content = None

_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

# Fragment ids the Foundation page renders; header links must target one.
KNOWN_FRAGMENTS = ("#live", "#courts", "#how", "#waitlist", "#faq")


def content_path():
    return settings.BASE_DIR / "content" / "rally.json"


def get_content():
    """Return the parsed content, loading it once per process."""
    global _content
    if _content is None:
        with _lock:
            if _content is None:
                _content = _load(content_path())
    return _content


def _load(path):
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ImproperlyConfigured(f"Cannot read content file {path}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ImproperlyConfigured(f"Content file {path} is not valid JSON: {exc}") from exc
    _validate(data, path)
    return data


def _require(data, dotted, kind, path):
    node = data
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            raise ImproperlyConfigured(f"Content file {path} is missing {dotted!r}.")
        node = node[part]
    if not isinstance(node, kind):
        raise ImproperlyConfigured(
            f"Content file {path}: {dotted!r} must be a {_kind_name(kind)}."
        )
    return node


def _kind_name(kind):
    return {str: "string", dict: "object", list: "list"}.get(kind, kind.__name__)


def _validate(data, path):
    if not isinstance(data, dict):
        raise ImproperlyConfigured(f"Content file {path}: the root must be an object.")
    for key in ("site.name", "site.title", "site.description", "header.navLabel",
                "header.cta", "hero.eyebrow", "hero.headline", "hero.headlineAccent",
                "hero.lead", "hero.primaryCta", "hero.secondaryCta",
                "hero.courtArtLabel", "hero.card.nearYouBadge",
                "live.eyebrow", "live.heading", "finder.eyebrow", "finder.heading",
                "how.eyebrow", "how.heading", "waitlist.eyebrow", "waitlist.heading",
                "faq.eyebrow", "faq.heading", "footer.legal", "footer.faq",
                "footer.email"):  # fmt: skip
        _require(data, key, str, path)

    default = _require(data, "hero.card.default", dict, path)
    for field in ("badge", "name", "line"):
        _require(default, field, str, f"{path} (hero.card.default)")
    by_zone = _require(data, "hero.card.byTimeZone", dict, path)
    for zone, entry in by_zone.items():
        where = f"{path} (hero.card.byTimeZone.{zone})"
        if not isinstance(entry, dict):
            raise ImproperlyConfigured(f"Content file {where} must be an object.")
        for field in ("name", "line"):
            _require(entry, field, str, where)

    for i, link in enumerate(_require(data, "header.nav", list, path)):
        where = f"{path} (header.nav[{i}])"
        if not isinstance(link, dict):
            raise ImproperlyConfigured(f"Content file {where} must be an object.")
        _require(link, "label", str, where)
        href = _require(link, "href", str, where)
        if href not in KNOWN_FRAGMENTS:
            raise ImproperlyConfigured(
                f"Content file {where}: href {href!r} must be one of {KNOWN_FRAGMENTS}."
            )

    for i, step in enumerate(_require(data, "how.steps", list, path)):
        where = f"{path} (how.steps[{i}])"
        _require(step, "title", str, where)
        _require(step, "body", str, where)
    for i, item in enumerate(_require(data, "faq.items", list, path)):
        where = f"{path} (faq.items[{i}])"
        _require(item, "q", str, where)
        _require(item, "a", str, where)


def fill(template, values) -> str:
    """Replace each ``{name}`` with ``str(values[name])`` in one pass.

    Unknown placeholders are left untouched, and replacement text is never
    scanned for further placeholders.
    """

    def replace(match):
        name = match.group(1)
        if name in values:
            return str(values[name])
        return match.group(0)

    return _PLACEHOLDER.sub(replace, template)
