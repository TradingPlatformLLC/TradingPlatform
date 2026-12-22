"""Calendar of market-moving dates.

Sources (no API keys needed):
  - computed: NYSE holidays, early closes, OPEX / quad witching, FOMC (market_calendar.py)
  - earnings of SPY's 50 biggest holdings from Yahoo Finance (yfinance): date, before the open or
    after the close, and the EPS / revenue estimates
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
from .spy_holdings import HIGH_WEIGHT, TOP_HOLDINGS, importance

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")

EARNINGS_TICKERS = list(TOP_HOLDINGS)  # SPY's 50 biggest holdings (spy_holdings.py)
EARNINGS_REFRESH_HOURS = 20  # earnings dates and times are re-read about once a day, in the background
KEEP_DAYS = 120  # fetched events older than this are dropped from the stored calendar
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
        events = parse_econ_feed(json.loads(resp.read()))
    if not events:  # every week has US releases: an empty answer or a changed format, not a quiet week
        raise RuntimeError("the feed had no US releases in it (format change?)")
    return events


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


def _cal_value(cal, key: str) -> float | None:
    try:
        v = cal.get(key) if isinstance(cal, dict) else cal.loc[key].dropna().iloc[0]
        v = float(v)
        return None if v != v else v
    except Exception:
        return None


def report_time(info: dict, d: date) -> tuple[str, str]:
    """(session, time_et) of a report on `d` from Yahoo's quote info: "before-open" / "after-close" with
    its clock time, or ("", "") when Yahoo only has an estimated date or no usable time."""
    if not info or info.get("isEarningsDateEstimate"):
        return "", ""
    ts = info.get("earningsTimestampStart") or info.get("earningsTimestamp")
    if not ts:
        return "", ""
    try:
        when = datetime.fromtimestamp(int(ts), ET)
    except (TypeError, ValueError, OSError):
        return "", ""
    if when.date() != d or (when.hour, when.minute) == (0, 0):
        return "", ""
    clock = when.strftime("%I:%M %p").lstrip("0") + " ET"
    if (when.hour, when.minute) < (9, 30):
        return "before-open", f"{clock} · before the open"
    if when.hour >= 16:
        return "after-close", f"{clock} · after the close"
    return "", ""


def earnings_event(sym: str, cal, info: dict | None, today: date) -> dict | None:
    """The calendar event for `sym`'s next report, or None."""
    dates = _earnings_dates(cal)
    if not dates:
        return None
    d = dates[0]
    d = d.date() if hasattr(d, "date") and callable(d.date) else d
    if not isinstance(d, date) or d < today:
        return None
    company, weight = TOP_HOLDINGS.get(sym, (sym, 0.0))
    session, time_et = report_time(info or {}, d)
    eps, rev = _cal_value(cal, "Earnings Average"), _cal_value(cal, "Revenue Average")
    estimated = len(dates) > 1 or bool((info or {}).get("isEarningsDateEstimate"))
    when = {"before-open": "Reports before the open: today's session is the reaction.",
            "after-close": "Reports after the close: the next session is the reaction."}.get(session, "")
    notes = " ".join(x for x in (
        f"{company}, about {weight:.1f}% of SPY." + (" Can move the whole index." if weight >= HIGH_WEIGHT else ""),
        f"EPS estimate ${eps:.2f}." if eps is not None else "",
        f"Revenue estimate ${rev / 1e9:.1f}B." if rev else "",
        when, "Date may be an estimate." if estimated else "") if x)
    return {"date": d.isoformat(), "time_et": time_et, "title": f"{sym} earnings", "category": "earnings",
            "importance": importance(weight), "notes": notes, "source": "yfinance",
            "symbol": sym, "company": company, "weight": weight, "session": session,
            "eps_estimate": eps, "revenue_estimate": rev, "date_estimated": estimated,
            "forecast": f"EPS ${eps:.2f}" if eps is not None else ""}


def fetch_earnings(tickers: list[str] | None = None) -> list[dict]:
    """The next report of each of SPY's top holdings (about a minute: two Yahoo calls per company,
    one at a time, so other downloads get their turn in between)."""
    import yfinance as yf

    from .yahoo import LOCK

    today = datetime.now(ET).date()
    out, failed = [], 0
    for sym in tickers or EARNINGS_TICKERS:
        try:
            with LOCK:  # one yfinance call at a time (see yahoo.py)
                t = yf.Ticker(sym)
                cal = t.calendar
            info = None
            if _earnings_dates(cal):
                try:
                    with LOCK:
                        info = t.info
                except Exception as exc:  # the time is a nice-to-have
                    log.info("earnings time lookup failed for %s: %s", sym, exc)
            e = earnings_event(sym, cal, info, today)
        except Exception as exc:
            log.warning("earnings lookup failed for %s: %s", sym, exc)
            failed += 1
            continue
        if e:
            out.append(e)
    total = len(tickers or EARNINGS_TICKERS)
    if failed and (not out or failed > total / 2):  # keep the dates we had rather than lose these companies'
        raise RuntimeError(f"{failed} of {total} earnings lookups failed")
    return out


def earnings_due(now: datetime | None = None) -> bool:
    """Re-read the earnings dates? Once every EARNINGS_REFRESH_HOURS, or when this version tracks
    companies the stored list doesn't have yet."""
    now = now or datetime.now(ET)
    stored = storage.load("calendar") or {}
    at = _checked(stored, "earnings")
    if not at or stored.get("earnings_tickers") != len(EARNINGS_TICKERS):
        return True
    return now - datetime.fromisoformat(at) >= timedelta(hours=EARNINGS_REFRESH_HOURS)


def _merge_earnings(stored: dict, earnings: list[dict] | None, error: str | None, now: datetime) -> dict:
    """The stored calendar with new earnings dates (or, after a failed lookup, the ones it had)."""
    today = now.date()
    old = stored.get("fetched_events", [])
    others = [e for e in old if e.get("source") != "yfinance"]
    if earnings is None:  # failed: keep what we had
        kept = [e for e in old if e.get("source") == "yfinance"]
    else:
        # Yahoo only lists upcoming earnings, and moves on to next quarter's date once a company has
        # reported: keep the last two weeks' reports (today's included) so their results can be shown.
        recent = (today - timedelta(days=14)).isoformat()
        new_keys = {(e["title"], e["date"]) for e in earnings}
        kept = [e for e in old if e.get("source") == "yfinance" and recent <= e["date"] <= today.isoformat()
                and (e["title"], e["date"]) not in new_keys] + earnings
    errors = [x for x in stored.get("errors") or [] if not x.startswith("earnings")] + ([f"earnings: {error}"] if error else [])
    out = {**stored, "fetched_events": others + kept, "errors": errors}
    if earnings is not None:
        out.update(earnings_checked_at=now.isoformat(), earnings_tickers=len(EARNINGS_TICKERS))
    else:
        out["earnings_checked_at"] = _checked(stored, "earnings")
    return out


async def refresh_earnings() -> dict:
    """Re-read the earnings dates and times (runs in the background: about a minute)."""
    import asyncio

    error, earnings = None, None
    try:
        earnings = await asyncio.to_thread(fetch_earnings)
    except Exception as exc:
        error = str(exc) or type(exc).__name__
    payload = _merge_earnings(storage.load("calendar") or {}, earnings, error, datetime.now(ET))
    storage.save("calendar", payload)
    if error:
        raise RuntimeError(error)
    return payload


async def refresh(days: int = 45, with_earnings: bool | None = None) -> dict:
    """Re-read this week's economic releases, and the earnings dates when `with_earnings` (None: when
    they're due, see earnings_due)."""
    import asyncio

    if with_earnings is None:
        with_earnings = earnings_due()
    econ, errors = [], []
    econ_ok = False
    # the economic feed first: it's one quick download, and the full scan waits for it
    try:
        econ = await asyncio.to_thread(fetch_econ_week)
        econ_ok = True
    except Exception as exc:
        errors.append(f"economic calendar: {exc}")
    earnings, earn_err = None, None
    if with_earnings:
        try:
            earnings = await asyncio.to_thread(fetch_earnings)
        except Exception as exc:
            earn_err = str(exc) or type(exc).__name__
    if not econ_ok and (earn_err or not with_earnings):
        raise RuntimeError("; ".join(errors + ([f"earnings: {earn_err}"] if earn_err else [])))
    stored = storage.load("calendar") or {}
    now = datetime.now(ET)
    week = week_of(now.date())
    old = stored.get("fetched_events", [])
    # keep previously fetched economic events (the feed only covers the current week)
    oldest = (now.date() - timedelta(days=KEEP_DAYS)).isoformat()
    fresh = {(e["title"], e["date"], e["time_et"]) for e in econ}
    kept = [e for e in old if e["date"] >= oldest and (e["title"], e["date"], e.get("time_et")) not in fresh]
    kept = [e for e in kept if e.get("source") != "econ-feed" or not (econ_ok and week[0] <= e["date"] <= week[1])]
    base = {**stored, "fetched_events": kept + econ}
    if with_earnings:
        base = _merge_earnings(base, earnings, earn_err, now)
    else:
        base["earnings_checked_at"] = _checked(stored, "earnings")
    errors += [x for x in base.get("errors") or [] if x.startswith("earnings")]
    payload = {**base, "updated_at": now.isoformat(), "errors": errors,
               "econ_checked_at": now.isoformat() if econ_ok else _checked(stored, "econ")}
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
