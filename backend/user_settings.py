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
# How often the scheduled full scan repeats after its first run of the day, until the close (0 = once a day).
REPEAT_CHOICES = (0, 30, 60, 90, 120, 180, 240)
# When the day's prediction gets its final grade: minutes after the close (4:00 PM, 1:00 PM on half
# days). Not before 15: Yahoo's daily bar holds the official close only from about 15 minutes after.
GRADE_CHOICES = (15, 30, 45, 60, 90, 120, 180, 240)
TRADE_STYLES = {  # how a new prediction is graded (see learning.HORIZONS)
    "0dte": "0DTE – graded on that day's open-to-close move",
    "1-2dte": "1–2 DTE – graded on the close-to-close move",
    "weekly": "Weekly (3–7 DTE) – graded on the move over 5 trading days",
}
# What the SPY charts show (chart gear menu). "type" is candles or line; the rest are on/off.
CHART_DEFAULTS = {
    "type": "candles",
    "volume": True,
    "sma20": True, "sma50": True, "sma200": True,
    "ema9": False, "ema21": False,
    "bbands": False,
    "vwap": True,
    "support_resistance": True,
    "session_hl": True,
    "prior_day_hl": True,
    "premarket_hl": False,
    "prev_close": True,
    "ext_shading": True,
}
_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/]{0,80}(:[A-Za-z0-9._\-]{1,40})?$")
_HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def defaults() -> dict:
    auto = settings.auto_scan_time if _HHMM.match(settings.auto_scan_time or "") else ""
    return {
        "timezone": "America/Chicago",
        "clock": "12h",
        "auto_scan_enabled": bool(auto),
        "auto_scan_time_et": auto or "08:45",
        "auto_scan_repeat_minutes": 0,
        "scan_on_start": settings.scan_on_start,
        "incremental_scans": True,   # later scans of the day re-score only categories with new headlines
        "quick_update_minutes": int(settings.quick_update_minutes),
        "ai_thinking": settings.ollama_think in {"on", "true"},
        "ai_model": "",              # Ollama model for scans and chat ("" = OLLAMA_MODEL from .env)
        "trade_style": "1-2dte",
        "grade_after_close_minutes": 15,
        "notify_topic": "",          # ntfy topic the phone subscribes to ("" = notifications off)
        "notify_when": "every",      # see notify.WHEN
        "notify_when_version": 2,    # 2: every scan has its own prediction to send (see get)
        "notify_data_problems": True,  # phone alert when a data source stops working (health.py)
        "notify_final_grade": True,    # the day's final grade, with why it was right or wrong (day_review.py)
        "chart": dict(CHART_DEFAULTS),
    }


def get() -> dict:
    saved = storage.load(KEY) or {}
    base = defaults()
    out = {**base, **{k: v for k, v in saved.items() if k in base}}
    if "notify_when_version" not in saved:  # chosen before later scans made predictions: send every scan now
        out["notify_when"] = base["notify_when"]
    out["chart"] = {**CHART_DEFAULTS, **{k: v for k, v in (saved.get("chart") or {}).items() if k in CHART_DEFAULTS}}
    return out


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
            "timezones": TIMEZONES, "quick_choices": list(QUICK_CHOICES), "trade_styles": TRADE_STYLES,
            "repeat_choices": list(REPEAT_CHOICES), "notify_choices": _notify_when(),
            # each choice as a clock time after a normal 4:00 PM close, in Eastern and in the chosen zone
            "grade_choices": [{"minutes": m, "et": _after_close(m),
                               "local": _convert(_after_close(m), ET, ZoneInfo(v["timezone"]))}
                              for m in GRADE_CHOICES]}


def _notify_when() -> dict:
    from .notify import WHEN

    return WHEN


def _after_close(minutes: int) -> str:
    total = 16 * 60 + minutes
    return f"{total // 60:02d}:{total % 60:02d}"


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
    for key in ("auto_scan_enabled", "scan_on_start", "ai_thinking", "incremental_scans", "notify_data_problems",
                "notify_final_grade"):
        if key in changes:
            v[key] = bool(changes[key])
    if "ai_model" in changes:
        name = str(changes["ai_model"] or "").strip()
        if name and not _MODEL.match(name):
            raise ValueError("that doesn't look like an Ollama model name")
        v["ai_model"] = "" if name == settings.ollama_model else name
    if "trade_style" in changes:
        if changes["trade_style"] not in TRADE_STYLES:
            raise ValueError("unknown trading style")
        v["trade_style"] = changes["trade_style"]
    if "quick_update_minutes" in changes:
        n = int(changes["quick_update_minutes"])
        if n not in QUICK_CHOICES:
            raise ValueError(f"quick update interval must be one of {QUICK_CHOICES}")
        v["quick_update_minutes"] = n
    if "auto_scan_repeat_minutes" in changes:
        n = int(changes["auto_scan_repeat_minutes"])
        if n not in REPEAT_CHOICES:
            raise ValueError(f"the full scan repeat must be one of {REPEAT_CHOICES} minutes")
        v["auto_scan_repeat_minutes"] = n
    if "notify_topic" in changes:
        from .notify import normalize_topic, topic_problem

        t = normalize_topic(str(changes["notify_topic"] or ""))
        if t and topic_problem(t):
            raise ValueError(topic_problem(t))
        v["notify_topic"] = t
    if "notify_when" in changes:
        if changes["notify_when"] not in _notify_when():
            raise ValueError("unknown notification choice")
        v["notify_when"] = changes["notify_when"]
    if "grade_after_close_minutes" in changes:
        n = int(changes["grade_after_close_minutes"])
        if n not in GRADE_CHOICES:
            raise ValueError(f"the final grade time must be one of {GRADE_CHOICES} minutes after the close")
        v["grade_after_close_minutes"] = n
    if "auto_scan_time_local" in changes:
        t = str(changes["auto_scan_time_local"])
        if not _HHMM.match(t):
            raise ValueError("scan time must look like 08:45")
        # Typed in the chosen time zone; kept in market (Eastern) time so it means the same moment
        # for the market even if the display time zone changes later.
        v["auto_scan_time_et"] = _convert(t, ZoneInfo(v["timezone"]), ET)
    if "chart" in changes:
        chart = changes["chart"]
        if not isinstance(chart, dict):
            raise ValueError("chart settings must be an object")
        for k, val in chart.items():
            if k not in CHART_DEFAULTS:
                raise ValueError(f"unknown chart setting {k!r}")
            if k == "type":
                if val not in ("candles", "line"):
                    raise ValueError("chart type must be candles or line")
                v["chart"]["type"] = val
            else:
                v["chart"][k] = bool(val)
    storage.save(KEY, v)
    return public(v)
