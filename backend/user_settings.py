"""Settings changed from the app's gear menu, saved in data/user_settings.json.

The values in .env are only the starting defaults; once something is changed in the app, the saved
value wins and is kept every time the program starts.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from . import storage
from .config import settings

ET = ZoneInfo("America/New_York")
KEY = "user_settings"

TIMEZONES = {
    "America/New_York": "Eastern Time (New York)",
    "America/Chicago": "Central Time (Chicago)",
    "America/Denver": "Mountain Time (Denver)",
    "America/Phoenix": "Arizona (Phoenix, no daylight saving)",
    "America/Los_Angeles": "Pacific Time (Los Angeles)",
    "America/Anchorage": "Alaska Time (Anchorage)",
    "Pacific/Honolulu": "Hawaii Time (Honolulu)",
}
QUICK_CHOICES = (0, 5, 10, 15, 30, 60)
_HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def defaults() -> dict:
    auto = settings.auto_scan_time if _HHMM.match(settings.auto_scan_time or "") else ""
    return {
        "timezone": "America/Chicago",
        "clock": "12h",
        "auto_scan_enabled": bool(auto),
        "auto_scan_time_et": auto or "08:45",
        "scan_on_start": settings.scan_on_start,
        "quick_update_minutes": int(settings.quick_update_minutes),
        "ai_thinking": settings.ollama_think in {"on", "true"},
    }


def get() -> dict:
    saved = storage.load(KEY) or {}
    return {**defaults(), **{k: v for k, v in saved.items() if k in defaults()}}


def _convert(hhmm: str, src: ZoneInfo, dst: ZoneInfo, on: date | None = None) -> str:
    h, m = (int(x) for x in hhmm.split(":"))
    on = on or datetime.now(dst).date()
    out = datetime.combine(on, time(h, m), tzinfo=src).astimezone(dst)
    return f"{out.hour:02d}:{out.minute:02d}"


def public(values: dict | None = None) -> dict:
    """Settings as the app shows them: the scan time in the chosen time zone, plus the choices."""
    v = values or get()
    return {**v,
            "auto_scan_time_local": _convert(v["auto_scan_time_et"], ET, ZoneInfo(v["timezone"])),
            "timezones": TIMEZONES, "quick_choices": list(QUICK_CHOICES)}


def update(changes: dict) -> dict:
    """Validate and save changes from the app; raises ValueError with a readable message."""
    v = get()
    if "timezone" in changes:
        if changes["timezone"] not in TIMEZONES:
            raise ValueError("unknown time zone")
        v["timezone"] = changes["timezone"]
    if "clock" in changes:
        if changes["clock"] not in ("12h", "24h"):
            raise ValueError("clock must be 12h or 24h")
        v["clock"] = changes["clock"]
    for key in ("auto_scan_enabled", "scan_on_start", "ai_thinking"):
        if key in changes:
            v[key] = bool(changes[key])
    if "quick_update_minutes" in changes:
        n = int(changes["quick_update_minutes"])
        if n not in QUICK_CHOICES:
            raise ValueError(f"quick update interval must be one of {QUICK_CHOICES}")
        v["quick_update_minutes"] = n
    if "auto_scan_time_local" in changes:
        t = str(changes["auto_scan_time_local"])
        if not _HHMM.match(t):
            raise ValueError("scan time must look like 08:45")
        # Typed in the chosen time zone; kept in market (Eastern) time so it means the same moment
        # for the market even if the display time zone changes later.
        v["auto_scan_time_et"] = _convert(t, ZoneInfo(v["timezone"]), ET)
    storage.save(KEY, v)
    return public(v)
