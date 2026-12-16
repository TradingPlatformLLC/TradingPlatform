"""Calendar of market-moving dates.

Sources (no API keys needed):
  - computed: NYSE holidays, early closes, OPEX / quad witching, FOMC (market_calendar.py)
  - mega-cap earnings dates from Yahoo Finance (yfinance)
  - this week's US economic releases (CPI, PPI, jobs, PCE, GDP, Fed speakers...) with forecast and
    previous values, from the free Forex Factory weekly calendar feed
"""

from __future__ import annotations

import json
import logging
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import storage
from .config import settings
from .event_info import enrich
from .event_results import attach
from .market_calendar import computed_events

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")

EARNINGS_TICKERS = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "AVGO", "TSLA", "BRK-B", "JPM",
                    "LLY", "V", "WMT", "COST", "ORCL", "NFLX"]
TOP_WEIGHTS = {"AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "AVGO", "TSLA"}
ECON_FEED = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"

_ECON_CATEGORY = [
    (("cpi", "ppi", "pce", "inflation", "price index"), "inflation"),
    (("fomc", "fed", "federal funds", "powell"), "fed"),
]


def _econ_category(title: str) -> str:
    t = title.lower()
    for words, cat in _ECON_CATEGORY:
        if any(w in t for w in words):
            return cat
    return "economy"


def parse_econ_feed(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        if r.get("country") != "USD" or r.get("impact") not in {"High", "Medium"}:
            continue
        try:
            when = datetime.fromisoformat(r["date"]).astimezone(ET)
        except (KeyError, ValueError):
            continue
        notes = ", ".join(f"{k} {r[k]}" for k in ("forecast", "previous") if r.get(k))
        all_day = when.hour == 0 and when.minute == 0
        out.append({
            "date": when.date().isoformat(),
            "time_et": "" if all_day else when.strftime("%I:%M %p").lstrip("0") + " ET",
            "title": r.get("title", "").strip(),
            "category": _econ_category(r.get("title", "")),
            "importance": "high" if r["impact"] == "High" else "medium",
            "notes": notes.capitalize(),
            "forecast": (r.get("forecast") or "").strip(), "previous": (r.get("previous") or "").strip(),
            "actual": (r.get("actual") or "").strip(),  # filled in by the feed after the release, when it has it
            "source": "econ-feed",
        })
    return out


def fetch_econ_week() -> list[dict]:
    req = urllib.request.Request(ECON_FEED, headers={"User-Agent": "spy-options-desk/1.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return parse_econ_feed(json.loads(resp.read()))


def _earnings_dates(cal) -> list:
    """yfinance's Ticker.calendar is a dict in recent versions and a DataFrame in older ones."""
    if cal is None:
        return []
    if isinstance(cal, dict):
        v = cal.get("Earnings Date") or []
        return v if isinstance(v, list) else [v]
    try:  # DataFrame
        return list(cal.loc["Earnings Date"].dropna())
    except Exception:
        return []


def fetch_earnings(tickers: list[str] = EARNINGS_TICKERS) -> list[dict]:
    import yfinance as yf

    from .yahoo import LOCK

    today = datetime.now(ET).date()
    out = []
    for sym in tickers:
        try:
            with LOCK:  # one yfinance call at a time (see yahoo.py)
                cal = yf.Ticker(sym).calendar
            dates = _earnings_dates(cal)
        except Exception as exc:
            log.warning("earnings lookup failed for %s: %s", sym, exc)
            continue
        if not dates:
            continue
        d = dates[0]
        d = d.date() if hasattr(d, "date") and callable(d.date) else d
        if not isinstance(d, date) or d < today:
            continue
        out.append({
            "date": d.isoformat(), "time_et": "", "title": f"{sym} earnings", "category": "earnings",
            "importance": "high" if sym in TOP_WEIGHTS else "medium",
            "notes": "Top-10 S&P 500 weight – can move the whole index." if sym in TOP_WEIGHTS
            else "Large S&P 500 company." + (" Date may be an estimate." if len(dates) > 1 else ""),
            "source": "yfinance",
        })
    return out


async def refresh(days: int = 45) -> dict:
    import asyncio

    earnings, econ, errors = [], [], []
    try:
        earnings = await asyncio.to_thread(fetch_earnings)
    except Exception as exc:
        errors.append(f"earnings: {exc}")
    try:
        econ = await asyncio.to_thread(fetch_econ_week)
    except Exception as exc:
        errors.append(f"economic calendar: {exc}")
    if not earnings and not econ and errors:
        raise RuntimeError("; ".join(errors))
    old = (storage.load("calendar") or {}).get("fetched_events", [])
    # keep previously fetched economic events (the feed only covers the current week)
    week_dates = {e["date"] for e in econ}
    kept = [e for e in old if e.get("source") == "econ-feed" and e["date"] not in week_dates]
    # Yahoo only lists upcoming earnings: keep the last two weeks' reports so their results can be shown.
    today = datetime.now(ET).date()
    recent = (today - timedelta(days=14)).isoformat()
    new_titles = {e["title"] for e in earnings}
    kept += [e for e in old if e.get("source") == "yfinance" and recent <= e["date"] < today.isoformat()
             and e["title"] not in new_titles]
    payload = {"updated_at": datetime.now(ET).isoformat(), "fetched_events": kept + econ + earnings,
               "errors": errors}
    storage.save("calendar", payload)
    return payload


def _dedupe(events: list[dict]) -> list[dict]:
    seen, out = set(), []
    for e in sorted(events, key=lambda e: (e["date"], e.get("source") != "computed")):
        key = (e["date"], e["title"].lower()[:28])
        if key not in seen:
            seen.add(key)
            out.append(e)
    return out


def get_events(days: int = 45, start: date | None = None) -> list[dict]:
    start = start or datetime.now(ET).date()
    end = start + timedelta(days=days)
    if settings.demo_mode:
        from .demo_data import sample_ai_events

        source = sample_ai_events()
    else:
        source = (storage.load("calendar") or {}).get("fetched_events", [])
    fetched = [e for e in source if start.isoformat() <= e["date"] <= end.isoformat()]
    return attach([enrich(e) for e in _dedupe(computed_events(start, end) + fetched)])


def recent_events(days: int = 3) -> list[dict]:
    """Events from the last few days (for their results)."""
    today = datetime.now(ET).date()
    return [e for e in get_events(days, today - timedelta(days=days)) if e["date"] < today.isoformat()]


def fetched_events() -> list[dict]:
    """The events from the feeds (economic releases and earnings), as stored."""
    return (storage.load("calendar") or {}).get("fetched_events", [])


def events_on(d: date) -> list[dict]:
    return [e for e in get_events(0, d) if e["date"] == d.isoformat()]
