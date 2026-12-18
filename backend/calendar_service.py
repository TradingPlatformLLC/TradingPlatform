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
import re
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

_INFLATION = ("cpi", "ppi", "pce", "inflation", "price index")
# The Fed itself: decisions, minutes, the chair and officials' speeches. Not the regional Fed banks'
# business surveys ("Philly Fed Manufacturing Index", "Empire State..."): those are economic data.
_FED = re.compile(r"\bfomc\b|federal funds|powell|\bfed chair|beige book|monetary policy|fed announcement"
                  r"|\bfed\b.*\bspeaks\b", re.I)


def _econ_category(title: str) -> str:
    t = title.lower()
    if any(w in t for w in _INFLATION):
        return "inflation"
    if _FED.search(t) and "manufacturing" not in t and "index" not in t:
        return "fed"
    return "economy"


def _wanted(r: dict) -> bool:
    """US releases rated High or Medium impact, plus Fed officials' speeches: the feed rates most of
    those Low, but a scheduled Fed speech is what the Fed category needs to know about."""
    if r.get("country") != "USD":
        return False
    if r.get("impact") in {"High", "Medium"}:
        return True
    return r.get("impact") == "Low" and _econ_category(r.get("title", "")) == "fed"


def parse_econ_feed(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        if not _wanted(r):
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
            "importance": {"High": "high", "Medium": "medium"}.get(r["impact"], "low"),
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
    econ_ok = earnings_ok = False
    # the economic feed first: it's one quick download, and the full scan waits for it
    try:
        econ = await asyncio.to_thread(fetch_econ_week)
        econ_ok = True
    except Exception as exc:
        errors.append(f"economic calendar: {exc}")
    try:
        earnings = await asyncio.to_thread(fetch_earnings)
        earnings_ok = True
    except Exception as exc:
        errors.append(f"earnings: {exc}")
    if not earnings_ok and not econ_ok:
        raise RuntimeError("; ".join(errors))
    stored = storage.load("calendar") or {}
    old = stored.get("fetched_events", [])
    now = datetime.now(ET)
    today = now.date()
    # keep previously fetched economic events (the feed only covers the current week)
    week = week_of(today)
    kept = [e for e in old if e.get("source") == "econ-feed" and not (econ_ok and week[0] <= e["date"] <= week[1])]
    # Yahoo only lists upcoming earnings, and moves on to next quarter's date once a company has
    # reported: keep the last two weeks' reports (today's included) so their results can be shown.
    recent = (today - timedelta(days=14)).isoformat()
    new_keys = {(e["title"], e["date"]) for e in earnings}
    kept += [e for e in old if e.get("source") == "yfinance" and recent <= e["date"] <= today.isoformat()
             and (e["title"], e["date"]) not in new_keys]
    if not earnings_ok:  # keep the upcoming ones we knew, too
        kept += [e for e in old if e.get("source") == "yfinance" and e["date"] > today.isoformat()]
    payload = {"updated_at": now.isoformat(), "fetched_events": kept + econ + earnings, "errors": errors,
               "econ_checked_at": now.isoformat() if econ_ok else _checked(stored, "econ"),
               "earnings_checked_at": now.isoformat() if earnings_ok else _checked(stored, "earnings")}
    storage.save("calendar", payload)
    return payload


def week_of(d: date) -> tuple[str, str]:
    """The economic feed's week (Sunday to Saturday) holding `d`, as ISO dates."""
    start = d - timedelta(days=(d.weekday() + 1) % 7)
    return start.isoformat(), (start + timedelta(days=6)).isoformat()


def _checked(stored: dict, which: str) -> str | None:
    """When the economic feed / earnings dates were last fetched successfully (calendars saved by
    older versions only have `updated_at`)."""
    if f"{which}_checked_at" in stored:
        return stored[f"{which}_checked_at"]
    failed = any(err.startswith("economic" if which == "econ" else "earnings") for err in stored.get("errors") or [])
    return None if failed else stored.get("updated_at")


EARNINGS_STALE_DAYS = 3  # earnings dates rarely move; older than this and they're re-checked before trusting


def coverage(today: date | None = None) -> dict:
    """How current the stored calendar is, for the Calendar page and the full scan's schedule.

    econ_ok: this week's economic releases have been fetched (the feed covers Sunday to Saturday, so
    next week's releases can only be known once that week starts). earnings_ok: the earnings dates
    were checked in the last few days."""
    today = today or datetime.now(ET).date()
    if settings.demo_mode:
        return {"econ_ok": True, "earnings_ok": True, "econ_through": week_of(today)[1], "problems": [],
                "econ_checked_at": None, "earnings_checked_at": None}
    stored = storage.load("calendar") or {}
    econ_at, earn_at = _checked(stored, "econ"), _checked(stored, "earnings")
    week = week_of(today)
    econ_ok = bool(econ_at) and datetime.fromisoformat(econ_at).astimezone(ET).date().isoformat() >= week[0]
    earnings_ok = bool(earn_at) and \
        (today - datetime.fromisoformat(earn_at).astimezone(ET).date()).days <= EARNINGS_STALE_DAYS
    problems = []
    if not econ_ok:
        problems.append("this week's economic releases haven't been fetched" + (
            f" (last fetched {datetime.fromisoformat(econ_at).astimezone(ET):%a %b %d})" if econ_at else ""))
    if not earnings_ok:
        problems.append("earnings dates haven't been checked in the last few days" if earn_at
                        else "earnings dates haven't been fetched")
    return {"econ_ok": econ_ok, "earnings_ok": earnings_ok, "econ_through": week[1] if econ_ok else None,
            "econ_checked_at": econ_at, "earnings_checked_at": earn_at, "problems": problems}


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
    # filed by today's rules, not those of the version that saved them (e.g. Philly Fed as "fed")
    fetched = [{**e, "category": _econ_category(e["title"])} if e.get("source") == "econ-feed" else e
               for e in fetched]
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
