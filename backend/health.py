"""Data health: is every free data source still delivering, and do its numbers still make sense?

Free sources fail quietly: Yahoo sends nothing for a symbol, a feed changes its format and parses to
zero rows, a cache keeps serving yesterday's numbers. Each would otherwise go unnoticed and slowly spoil
the predictions and the learning. After every quick update and full scan the app runs these checks.

A check that fails once is often a passing hiccup, so a problem is only "confirmed" when it fails
CONFIRM_CHECKS times in a row, or keeps failing for CONFIRM_AFTER. Then a phone notification goes out
(the same ntfy topic as the scores), and another once it's fixed; a problem still there a day later is
mentioned again. The app's header shows the state, and the Data health panel lists every check with
a report to copy.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import storage
from .config import settings
from .market_calendar import is_trading_day, market_close

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
KEY = "data_health"

CONFIRM_CHECKS = 2
CONFIRM_AFTER = timedelta(minutes=45)
REMIND_AFTER = timedelta(hours=24)
MAX_LOG = 100

NAMES = {
    "spy_daily": "SPY daily prices",
    "spy_intraday": "SPY intraday bars (1 Day / 1 Week charts)",
    "vix": "VIX",
    "vix_family": "VIX9D / VIX3M / VVIX",
    "straddle": "Option straddle (expected move)",
    "positioning": "Options positioning (option chain)",
    "breadth": "Top 10 holdings & breadth",
    "world": "Futures & world markets",
    "econ_calendar": "Economic calendar",
    "earnings": "Earnings calendar",
    "news": "News headlines",
    "ai": "Local AI (Ollama)",
    "grading": "Grading & learning",
}


# ---------------------------------------------------------------- when things should be fresh

def _session(now: datetime) -> str:
    """"closed" (weekend / holiday), "pre", "open" (from 15 minutes after the open) or "after"."""
    d = now.date()
    if not is_trading_day(d):
        return "closed"
    h, m = market_close(d)
    if (now.hour, now.minute) < (9, 45):
        return "pre"
    if (now.hour, now.minute) >= (h, m):
        return "after"
    return "open"


def _last_trading_day(now: datetime):
    d = now.date()
    if is_trading_day(d) and (now.hour, now.minute) >= (9, 30):
        return d
    d -= timedelta(days=1)
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d


# ---------------------------------------------------------------- the checks
# Each returns (True, detail) when fine, (False, detail) for a problem, or (None, detail) when it can't
# be judged right now (e.g. intraday data on a weekend).

def check_market(t: dict | None, now: datetime) -> dict[str, tuple[bool | None, str]]:
    out: dict[str, tuple[bool | None, str]] = {}
    if not t:
        return {"spy_daily": (False, "the SPY data couldn't be built at all")}
    sess = _session(now)
    src = t.get("data_source")
    hist = t.get("history") or []
    last = hist[-1]["date"] if hist else None
    want = _last_trading_day(now).isoformat()
    price = t.get("price") or 0
    if src == "demo":
        out["spy_daily"] = (False, "Yahoo sent no SPY prices: the app fell back to SAMPLE data")
    elif src == "cache":
        out["spy_daily"] = (False, "the SPY download failed; showing the last saved prices")
    elif not 50 < price < 5000:
        out["spy_daily"] = (False, f"SPY price {price} looks wrong")
    elif last and last < want:
        out["spy_daily"] = (False, f"latest daily bar is {last}, expected {want}")
    else:
        out["spy_daily"] = (True, f"SPY {price:.2f}, latest bar {last}")

    missing = t.get("frames_missing") or {}
    if sess == "open":
        out["spy_intraday"] = (False, "; ".join(f"{k}: {v}" for k, v in missing.items())) if missing \
            else (True, "1 Day and 1 Week chart scores built")
    else:
        out["spy_intraday"] = (None, "checked during the session")

    v = t.get("vol_regime")
    if not v or v.get("vix") is None:
        out["vix"] = (False, "no VIX reading")
    elif not 5 <= v["vix"] <= 120:
        out["vix"] = (False, f"VIX {v['vix']} looks wrong")
    else:
        out["vix"] = (True, f"VIX {v['vix']:.1f}")
    if v:
        gone = [n for k, n in (("vix9d", "VIX9D"), ("vix3m", "VIX3M"), ("vvix", "VVIX")) if v.get(k) is None]
        out["vix_family"] = (False, f"missing: {', '.join(gone)}") if gone else (True, "all three read")

    s = t.get("straddle")
    if not s:
        out["straddle"] = (False, "no at-the-money straddle from the SPY option chain") if sess != "closed" \
            else (None, "checked on trading days")
    elif not 0.05 <= (s.get("move_pct") or 0) <= 15:
        out["straddle"] = (False, f"expected move {s.get('move_pct')}% looks wrong")
    elif sess == "open" and s.get("priced_by") == "last":
        out["straddle"] = (False, "no live bid/ask during the session (priced from last trades)")
    else:
        out["straddle"] = (True, f"±{s['move_pct']:.2f}% to {s['expiry']}")

    p = t.get("positioning")
    if not p or not p.get("regime"):
        out["positioning"] = (False, "the option chain gave no usable open interest") if sess == "open" \
            else (None, "no open interest right now; checked during the session")
    elif not p.get("strikes") or (p.get("pcr_oi") or 0) <= 0:
        out["positioning"] = (False, "option chain parsed but open interest looks empty")
    else:
        out["positioning"] = (True, f"dealers {p['regime']} gamma, {len(p['expiries'])} expiries")

    b = t.get("breadth") or {}
    n = len([q for q in (b.get("quotes") or {}).values() if q])
    want_n = len(b.get("weights") or {}) or 10
    out["breadth"] = (True, f"{n} of {want_n} holdings priced") if n >= want_n - 2 \
        else (False, f"only {n} of {want_n} holdings priced")

    from .world import last_trade

    w = t.get("world") or {}
    rows = w.get("markets") or []
    if len(rows) < 10:
        out["world"] = (False, f"only {len(rows)} of 13 markets came back")
    else:
        es = next((r for r in rows if r["symbol"] == "ES=F"), None)
        old = es and es.get("time") and sess in ("pre", "open") and \
            datetime.fromisoformat(es["time"]).astimezone(ET) < now - timedelta(hours=6)
        out["world"] = (False, f"S&P futures price is old: Yahoo's latest is from {last_trade(es)}") if old \
            else (True, f"{len(rows)} of 13 markets")
    return out


def check_calendar(cov: dict, events: list[dict], earnings_error: str | None, now: datetime) -> dict:
    out = {}
    from .calendar_service import week_of

    first, last = week_of(now.date())
    week = [e for e in events if e.get("source") == "econ-feed" and first <= e["date"] <= last]
    if not cov.get("econ_ok"):
        out["econ_calendar"] = (False, "; ".join(p for p in cov.get("problems") or [] if "economic" in p) or "not current")
    elif now.weekday() < 5 and not week:
        out["econ_calendar"] = (False, "this week's feed parsed to zero releases (format change?)")
    else:
        out["econ_calendar"] = (True, f"{len(week)} releases this week")
    upcoming = [e for e in events if e.get("source") == "yfinance" and e["date"] >= now.date().isoformat()]
    if earnings_error:
        out["earnings"] = (False, f"last lookup failed: {earnings_error}")
    elif not cov.get("earnings_ok"):
        out["earnings"] = (False, "earnings dates not checked in the last few days")
    elif len(upcoming) < 20:
        out["earnings"] = (False, f"only {len(upcoming)} upcoming reports known for SPY's top 50 (expected most of them)")
    else:
        out["earnings"] = (True, f"{len(upcoming)} upcoming reports")
    return out


def check_news(stats: dict) -> dict:
    """`stats`: news_sources.stats since the last full scan."""
    g = stats.get("google") or {}
    if not g.get("calls"):
        return {"news": (None, "checked after a full scan")}
    if g.get("failures", 0) >= g["calls"] * 0.5:
        return {"news": (False, f"Google News failed on {g['failures']} of {g['calls']} searches ({g.get('last_error')})")}
    if g.get("items", 0) == 0:
        return {"news": (False, f"Google News answered {g['calls']} searches but gave no headlines (format change?)")}
    return {"news": (True, f"{g['items']} headlines from {g['calls']} searches")}


def check_scan(scan: dict | None, grade: dict | None) -> dict:
    out = {}
    if scan and scan.get("status") == "failed":
        err = scan.get("error") or "unknown error"
        out["ai"] = (False, f"the last full scan failed: {err}")
    elif scan and scan.get("status") == "done":
        out["ai"] = (True, "last full scan finished")
    if grade and grade.get("error"):
        out["grading"] = (False, f"final grade failed: {grade['error']}")
    elif grade and grade.get("last_run"):
        out["grading"] = (True, "last final grade ran")
    return out


# ---------------------------------------------------------------- state, alerts

def load() -> dict:
    return storage.load(KEY) or {"checks": {}, "log": []}


def record(results: dict[str, tuple[bool | None, str]], now: datetime | None = None) -> dict:
    """Update the saved state with new results. Returns {"new": [...], "fixed": [...], "remind": [...]}:
    the checks to notify about now."""
    now = now or datetime.now(ET)
    st = load()
    checks, log_ = st.setdefault("checks", {}), st.setdefault("log", [])
    out = {"new": [], "fixed": [], "remind": []}
    for key, (ok, detail) in results.items():
        c = checks.setdefault(key, {"status": "unknown", "bad_count": 0})
        c.update(name=NAMES.get(key, key), detail=detail, checked_at=now.isoformat())
        if ok is None:
            if c["status"] != "problem":  # an open problem stays open until it's seen fixed
                c["status"] = "skip"
            continue
        if ok:
            if c.get("alerted"):
                out["fixed"].append(key)
            if c.get("logged") or c.get("alerted"):
                log_.append({"at": now.isoformat(), "key": key, "event": "fixed", "detail": detail})
            c.update(status="ok", last_ok=now.isoformat(), bad_count=0, first_bad=None, alerted=False, logged=False, last_alert=None)
            continue
        c["bad_count"] = c.get("bad_count", 0) + 1
        c["first_bad"] = c.get("first_bad") or now.isoformat()
        long_bad = now - datetime.fromisoformat(c["first_bad"]) >= CONFIRM_AFTER
        if c["bad_count"] >= CONFIRM_CHECKS or long_bad:
            c["status"] = "problem"
            if not c.get("alerted"):
                c.update(alerted=True, last_alert=now.isoformat())
                out["new"].append(key)
                if not c.get("logged"):
                    log_.append({"at": now.isoformat(), "key": key, "event": "problem", "detail": detail})
                c["logged"] = True
            elif now - datetime.fromisoformat(c["last_alert"]) >= REMIND_AFTER:
                c["last_alert"] = now.isoformat()
                out["remind"].append(key)
        else:
            c["status"] = "watching"  # failed once: confirmed if it fails again
    st["log"] = log_[-MAX_LOG:]
    st["last_check"] = now.isoformat()
    storage.save(KEY, st)
    return out


def not_delivered(changes: dict) -> None:
    """The phone alert couldn't be sent (often the same internet problem it was about): try again at the
    next check instead of counting it as sent."""
    st = load()
    for key in changes["new"] + changes["remind"]:
        c = st["checks"].get(key)
        if c and c.get("status") == "problem":
            c.update(alerted=False, last_alert=None)
    storage.save(KEY, st)


def summary() -> dict:
    """For the header: how many confirmed problems, and which."""
    if settings.demo_mode:
        return {"demo": True, "problems": 0, "watching": 0, "names": [], "last_check": None}
    st = load()
    bad = [c["name"] for c in st.get("checks", {}).values() if c.get("status") == "problem"]
    watching = [c["name"] for c in st.get("checks", {}).values() if c.get("status") == "watching"]
    return {"demo": False, "problems": len(bad), "watching": len(watching), "names": bad,
            "last_check": st.get("last_check")}


def details() -> dict:
    st = load()
    order = list(NAMES)
    checks = sorted(({"key": k, **v} for k, v in st.get("checks", {}).items()),
                    key=lambda c: order.index(c["key"]) if c["key"] in order else 99)
    return {**summary(), "checks": checks, "log": list(reversed(st.get("log", [])))[:30],
            "report": report(checks)}


def report(checks: list[dict]) -> str:
    """Plain text to paste into a message asking for a fix."""
    from .config import APP_VERSION

    lines = [f"SPY Options Desk data health report – version {APP_VERSION} – {datetime.now(ET):%Y-%m-%d %H:%M} ET"]
    for c in checks:
        if c.get("status") in ("problem", "watching"):
            since = f" since {c['first_bad'][:16].replace('T', ' ')}" if c.get("first_bad") else ""
            lines.append(f"- {c['status'].upper()}: {c['name']}{since}: {c.get('detail')}")
    if len(lines) == 1:
        lines.append("All checks OK.")
    lines.append("OK: " + ", ".join(c["name"] for c in checks if c.get("status") == "ok"))
    return "\n".join(lines)


def message(changes: dict) -> tuple[str, str, str, int] | None:
    """(title, text, tags, priority) for the phone, or None when there's nothing to say."""
    st = load().get("checks", {})
    bad = changes["new"] + changes["remind"]
    if bad:
        lines = [f"{st[k]['name']}: {st[k].get('detail')}" for k in bad]
        fixed = [st[k]["name"] for k in changes["fixed"]]
        title = ("Data problem: " if len(bad) == 1 else f"{len(bad)} data problems: ") + st[bad[0]]["name"]
        text = "\n".join(lines) + ("\nFixed: " + ", ".join(fixed) if fixed else "") + \
            "\nOpen the app's Data health panel (header) and copy the report to get it fixed."
        return title, text, "warning", 4
    if changes["fixed"]:
        names = [st[k]["name"] for k in changes["fixed"]]
        return "Data fixed: " + ", ".join(names), "These data sources are working again.", "white_check_mark", 2
    return None
