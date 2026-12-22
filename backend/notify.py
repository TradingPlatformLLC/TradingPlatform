"""Phone notifications of the scan's scores through ntfy (https://ntfy.sh, free, no account).

The phone runs the free ntfy app and subscribes to a private topic name (Settings, "Phone
notifications"); the app posts a short message to that topic after a full scan:

    Friday, December 18, 2026 · 7:52 AM CST
    SPY 680.25 (+0.30% from the 678.20 close) · pre-market
    Expected range by today's (Fri Dec 18) close: 675.15–685.35 (±$5.10, ±0.75%)
    Day score +34 Bullish · News +40 · Charts +25 · confirmed
    Today's close forecast: ▲ +0.42% → 683.12 (680.50–686.00) · 62% chance up
    Options: Bullish – lean long: bull put spreads or modest call positions...
    Today: 7:30 AM CST CPI m/m (forecast 0.3%) · 1:00 PM CST FOMC rate decision

Everything in it is about TODAY. The expected range is always to today's close: with 0DTE in Settings
it's the options market's own number (today's at-the-money straddle); with 1-2 DTE or weekly it's the
VIX estimate for the rest of today. Automatic notifications are only sent in pre-market and during the
session, never in the evening, overnight or at the weekend.

Anyone who knows a topic name can read it, so the name should be long and random (Settings makes
one up). When to send (Settings): after the day's first full scan (the one Score History saves), also
after later scans when the day score moves 20+ points or changes label, or after every full scan.
"""

from __future__ import annotations

import logging
import math
import re
import secrets
import string
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

from . import storage
from .config import settings

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")

TOPIC_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
WHEN = {
    "every": "After every full scan, with its new prediction",
    "first": "After the morning scan only (the day's first full scan)",
    "changes": "Morning scan, plus later scans when the score moves 20+ points",
}
BIG_CHANGE = 20
STATE_KEY = "notify_state"
ARROW = {"up": "▲", "down": "▼", "flat": "■"}


def normalize_topic(raw: str) -> str:
    """Just the topic name, from whatever was typed: "ntfy.sh/MyTopic", "https://ntfy.sh/MyTopic/" or
    the ntfy app's share link all become "MyTopic"."""
    t = (raw or "").strip()
    t = re.sub(r"^[a-z]+://", "", t, flags=re.I).strip("/ ")
    if "/" in t:
        t = t.rsplit("/", 1)[1]
    return t.strip()


def topic_problem(topic: str) -> str | None:
    """Why a topic name won't work, in plain words (None if it's fine)."""
    t = (topic or "").strip()
    if re.fullmatch(r"[\d\s()+.-]{7,}", t):
        return ("That looks like a phone number. ntfy doesn't use phone numbers: click Make one up, then "
                "subscribe to that name in the ntfy app on your phone")
    if not TOPIC_RE.match(t):
        return "The topic name must be 6-64 letters, numbers, - or _ (no spaces)"
    return None


def topic_url(topic: str) -> str:
    return f"{settings.ntfy_server.rstrip('/')}/{topic}"


def new_topic() -> str:
    """A private topic name: hard to guess, easy to type into the phone app."""
    return "spydesk-" + "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(12))


def send(topic: str, title: str, message: str, tags: str = "", priority: int = 3) -> None:
    """Post one notification. Raises on failure (no internet, ntfy down, bad topic)."""
    topic = normalize_topic(topic)
    problem = topic_problem(topic)
    if problem:
        raise ValueError(problem)
    req = urllib.request.Request(topic_url(topic), data=message.encode("utf-8"),
                                 method="POST", headers={"Title": _ascii(title), "Priority": str(priority),
                                                         "User-Agent": "spy-options-desk/1.0",
                                                         **({"Tags": tags} if tags else {})})
    with urllib.request.urlopen(req, timeout=15) as resp:
        resp.read()


def _ascii(text: str) -> str:
    """HTTP headers only take plain characters (the message itself can hold any)."""
    return text.replace("–", "-").replace("→", "->").encode("ascii", "replace").decode()


def _signed(x) -> str:
    return f"{x:+.0f}"


def _local_time(time_et: str, date_iso: str, tz: ZoneInfo) -> str:
    """'8:30 AM ET' on a date -> '7:30 AM CST' in the chosen time zone."""
    m = re.match(r"(\d{1,2}):(\d{2})\s*([AP]M)", time_et or "", re.I)
    if not m:
        return time_et or ""
    h = int(m.group(1)) % 12 + (12 if m.group(3).upper() == "PM" else 0)
    t = datetime.fromisoformat(date_iso).replace(hour=h, minute=int(m.group(2)), tzinfo=ET).astimezone(tz)
    return t.strftime("%I:%M %p").lstrip("0") + " " + t.tzname()


SESSION_TEXT = {"pre-market": "pre-market", "after-hours": "after hours", "closed": "last close"}


def price_line(tech: dict) -> str | None:
    """'SPY 680.25 (+0.30% from the 678.20 close) · pre-market'"""
    q = tech.get("quote") or {}
    price = q.get("price") or tech.get("price")
    if not price:
        return None
    ch = q.get("change_pct") if q.get("price") else tech.get("change_pct")
    ref = q.get("ref_close") or (round(price / (1 + ch / 100), 2) if ch is not None else None)
    when = SESSION_TEXT.get(q.get("session"), "")
    return (f"SPY {price:.2f}" + (f" ({ch:+.2f}% from the {ref:.2f} close)" if ch is not None and ref else "")
            + (f" · {when}" if when else ""))


def range_line(straddle: dict | None, now: datetime, spot: float | None = None,
               vix: float | None = None) -> str | None:
    """'Expected range by today's (Fri Dec 18) close: 675.15–685.35 (±$5.10, ±0.75%)': always TODAY's
    close. With 0DTE that's the options market's own number (the at-the-money straddle for today's
    expiry). When your Settings expiry isn't today (1-2 DTE, weekly) it's the VIX estimate for the rest
    of today instead. After today's close there's no line: the day is over."""
    from .volatility import time_left

    now = now.astimezone(ET)
    left = time_left(now.date(), now)
    if left <= 0:
        return None
    s = straddle or {}
    day = f"today's ({now:%a %b %d})"
    if s.get("move") and s.get("range") and s.get("expiry") and \
            datetime.fromisoformat(s["expiry"]).date() == now.date():
        return (f"Expected range by {day} close: {s['range'][0]:.2f}–{s['range'][1]:.2f} "
                f"(±${s['move']:.2f}, ±{s['move_pct']:.2f}%)")
    if not spot or not vix:
        return None
    move = spot * vix / 100 * math.sqrt(max(left, 0.05) / 252)
    return (f"Expected range by {day} close: {spot - move:.2f}–{spot + move:.2f} "
            f"(±${move:.2f}, ±{move / spot * 100:.2f}%, VIX estimate)")


def _forecast_text(fc: dict) -> str:
    rng = fc.get("range") or []
    return (f"{ARROW.get(fc.get('direction'), '')} {fc['change_pct']:+.2f}% → {fc['close']:.2f}"
            + (f" ({rng[0]:.2f}–{rng[1]:.2f})" if len(rng) == 2 else "")
            + (f" · {fc['prob_up']}% chance up" if fc.get("prob_up") is not None else ""))


def _made(fc: dict, tz: ZoneInfo) -> str:
    """' (7:52 AM)': when a forecast was made, in the chosen time zone."""
    if not fc.get("made_at"):
        return ""
    return f" ({datetime.fromisoformat(fc['made_at']).astimezone(tz).strftime('%I:%M %p').lstrip('0')})"


def compose(dash: dict, tz_name: str = "America/New_York", label: str = "Morning scan",
            now: datetime | None = None) -> tuple[str, str, str]:
    """(title, message, tags) from the dashboard data after a scan."""
    tz = ZoneInfo(tz_name)
    now = (now or datetime.now(ET)).astimezone(tz)
    o, bias = dash["overall"], dash.get("bias") or {}
    tech = dash.get("technicals") or {}
    title = f"{now:%a %b} {now.day} - SPY {_signed(o['score'])} {o['label']} ({label})"
    align = (o.get("alignment") or {}).get("status", "")
    lines = [f"{now:%A, %B} {now.day}, {now:%Y} · {now.strftime('%I:%M %p').lstrip('0')} {now.tzname()}"]
    q = tech.get("quote") or {}
    spot = q.get("price") or tech.get("price")
    vix = (tech.get("vol_regime") or {}).get("vix") or (tech.get("indicators") or {}).get("vix")
    from .learning import is_trading_day, prediction_blocked
    if prediction_blocked(now):
        et = now.astimezone(ET)
        lines.append("Market closed – these are today's final numbers. " if is_trading_day(et.date()) and et.hour >= 12
                     else "Market closed – these are the last scan's numbers. ")
        lines[-1] += "The next prediction arrives after the next trading day's first full scan."
    from .positioning import short_line
    from .world import futures_line
    lines += [x for x in (price_line(tech), futures_line(tech.get("world")) if now.astimezone(ET).hour < 10 else None,
                          range_line(tech.get("straddle"), now, spot, vix), short_line(tech.get("positioning"))) if x]
    lines.append(f"Day score {_signed(o['score'])} {o['label']} · News {_signed(o['news_score'])} · "
                 f"Charts {_signed(o['technical_score'])}" + (f" · {align}" if align else ""))
    fc = (dash.get("saved_prediction") or {}).get("forecast")
    new = dash.get("new_forecast")
    if fc and fc.get("close"):
        name = f"Original forecast{_made(fc, tz)}" if new else "Today's close forecast"
        lines.append(f"{name}: {_forecast_text(fc)}")
    if new and new.get("close"):
        lines.append(f"New prediction{_made(new, tz)}: {_forecast_text(new)}")
    if bias.get("bias"):
        lines.append(f"Options: {bias['bias']} – {bias.get('idea', '')}")
    for c in (bias.get("cautions") or [])[:2]:
        lines.append(f"⚠ {c}")
    events = [e for e in dash.get("events_today") or [] if e.get("importance") in ("high", "medium")
              and e.get("category") != "holiday"]
    if events:
        lines.append("Today: " + " · ".join(
            f"{_local_time(e.get('time_et', ''), e['date'], tz) + ' ' if e.get('time_et') else ''}{e['title']}"
            + (f" (forecast {e['forecast']})" if e.get("forecast") else "") for e in events[:5]))
    lines.append("Decision support only, not financial advice.")
    tags = "chart_with_upwards_trend" if o["score"] >= 20 else "chart_with_downwards_trend" if o["score"] <= -20 \
        else "left_right_arrow"
    return title, "\n".join(lines), tags


def should_send(when: str, first_of_day: bool, score: float, label: str, today: str) -> bool:
    """Whether this finished scan gets a notification, given what was last sent today."""
    last = storage.load(STATE_KEY) or {}
    sent_today = last.get("date") == today
    if when == "every":
        return True
    if first_of_day and not sent_today:
        return True
    if when == "changes" and sent_today:
        return abs(score - last.get("score", 0)) >= BIG_CHANGE or label != last.get("label")
    return False


def remember(score: float, label: str, today: str) -> None:
    storage.save(STATE_KEY, {"date": today, "score": score, "label": label, "sent_at": datetime.now(ET).isoformat()})
