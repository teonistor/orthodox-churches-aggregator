"""Configuration and the hand-maintained colour -> archdiocese legend."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_SETTINGS = {
    "map": {
        "mid": "1lV7r8sqQkIOjiSQ0IJCPhu1v9pvC8vk",
        "hl": "en",
        "timeout": 30,
    },
    "collector": {
        "user_agent": "OFSJB-Directory-Collector/1.0",
        "request_delay": 1.0,
        "max_pages_per_site": 3,
        "max_feeds_per_site": 4,
        "max_response_bytes": 5_000_000,
        "fetch_sites": True,
        "include_facebook": False,
        "respect_robots": True,
        "follow_update_links": True,
    },
    "places_api": {
        "enabled": False,
        "api_key_env": "GOOGLE_MAPS_API_KEY",
        "persist": False,
        "use_websites": False,
        "resolve_missing": False,
    },
    "output": {"data_dir": "data"},
}


def _merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_settings(path: Path | None = None) -> dict:
    """Load config/settings.toml, falling back to built-in defaults."""
    path = path or ROOT / "config" / "settings.toml"
    settings = DEFAULT_SETTINGS
    if path.exists():
        with path.open("rb") as handle:
            settings = _merge(settings, tomllib.load(handle))
    return settings


_STYLE_RE = re.compile(r"icon-1670-([0-9A-Fa-f]{6})")


def style_colour(style_url: str | None) -> str | None:
    """Return the six-digit colour code from a My Maps style URL."""
    if not style_url:
        return None
    match = _STYLE_RE.search(style_url)
    if match:
        return match.group(1).upper()
    # Fall back to an inline KML colour (AABBGGRR) if there is no style URL.
    return None


def _clean_value(value: str) -> str | None:
    value = value.strip()
    if not value:
        return None
    if (value.startswith('"') and value.endswith('"')) or (
        value.startswith("'") and value.endswith("'")
    ):
        value = value[1:-1].strip()
    # Drop a trailing comment only when it is clearly a comment.
    value = re.split(r"\s+#\s+", value, maxsplit=1)[0].strip()
    return value or None


def load_legend(path: Path | None = None) -> dict[str, dict[str, str | None]]:
    """Read archdioceses.yml tolerantly.

    Supported forms::

        E65100:
          name: Greek Orthodox Archdiocese ...
          note: orange, 87 pins

        E65100: Greek Orthodox Archdiocese ...
        E65100: (orange) 87          # placeholder, treated as a note

    The file deliberately does not require PyYAML so cron needs no venv.
    """
    path = path or ROOT / "archdioceses.yml"
    legend: dict[str, dict[str, str | None]] = {}
    current: str | None = None
    if not path.exists():
        return legend

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue

        top = re.match(r"^([0-9A-Fa-f]{6}):\s*(.*)$", line)
        if top:
            current = top.group(1).upper()
            legend.setdefault(current, {"name": None, "note": None})
            rest = top.group(2).strip()
            if rest:
                cleaned = _clean_value(rest)
                if cleaned and re.match(r"^\([^)]*\)\s*\d*$", cleaned):
                    legend[current]["note"] = cleaned
                else:
                    legend[current]["name"] = cleaned
            continue

        nested = re.match(r"^\s+(name|note):\s*(.*)$", line)
        if nested and current:
            legend[current][nested.group(1)] = _clean_value(nested.group(2))

    return legend


def archdiocese_for(colour: str | None, legend: dict) -> tuple[str, bool]:
    """Return (display name, whether an official name is configured)."""
    if not colour:
        return "Unassigned (no colour)", False
    entry = legend.get(colour.upper()) or {}
    name = entry.get("name")
    if name:
        return str(name), True
    return f"Unassigned ({colour.upper()})", False
