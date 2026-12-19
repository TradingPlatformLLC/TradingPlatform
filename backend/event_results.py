"""Actual results of calendar events once they've happened: economic releases (Retail Sales came in
at +0.6% against a +0.3% forecast) and earnings (EPS reported versus the estimate).

Where the numbers come from (no API keys):
  - economic releases: the calendar feed's own "actual" value when it has one; otherwise, during a
    full scan, the local model reads recent headlines about the release and pulls out the reported
    number. It is told to report only a number the headlines actually state, so "not found yet" is
    a normal answer and the next full scan tries again.
  - earnings: Yahoo Finance's reported EPS and estimate for that report date.

Results are kept in storage under "event_results", keyed by date and title, and attached to calendar
events as `result`.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from . import storage

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")

STORE_KEY = "event_results"
LOOKBACK_DAYS = 7       # look for results of events up to a week old
MAX_ATTEMPTS = 4        # full scans that try to find a release's number before giving up
MAX_PER_SCAN = 10       # AI lookups in one full scan, newest first
RELEASE_DELAY = timedelta(minutes=10)  # give the news a few minutes after the release time
EARNINGS_REPORTED = (16, 30)  # an earnings date with no time: results are out after the close


def event_key(e: dict) -> str:
    return f"{e['date']}|{' '.join(e['title'].lower().split())}"


def load() -> dict:
    return storage.load(STORE_KEY) or {}


def _save(key: str, result: dict) -> None:
    data = load()
    data[key] = result
    cutoff = (date.today() - timedelta(days=60)).isoformat()
    storage.save(STORE_KEY, {k: v for k, v in data.items() if k[:10] >= cutoff})


# ---------------------------------------------------------------- comparing numbers

_NUM = re.compile(r"[-+−]?\d+(?:[.,]\d+)?")
_SCALE = {"k": 1e3, "m": 1e6, "b": 1e9, "t": 1e12}


def number(text: str | None) -> float | None:
    """0.3% -> 0.3, 215K -> 215000, -1.2B -> -1.2e9; None when there's no number."""
    if not text:
        return None
    m = _NUM.search(str(text))
    if not m:
        return None
    v = float(m.group().replace("−", "-").replace(",", ""))
    rest = str(text)[m.end():m.end() + 1].lower()
    return v * _SCALE.get(rest, 1)


# A reported number as the AI must give it: optional sign, digits, optional unit ("-2.3", "+0.6%", "227K").
_CLEAN = re.compile(r"^[+-]?\d[\d,]*(?:\.\d+)?(?:%|[KMBT])?$")
_AI_NUM = re.compile(r"([+\-−]?)\s*(\d[\d,]*(?:\.\d+)?)\s*(%|[kmbt](?![a-z]))?", re.I)
# A number in a headline, with its sign: "-2.3", "minus 2.3", "+0.6%". A hyphen counts as a minus sign
# only when it doesn't follow a letter or digit (so "2.1-2.3%" isn't read as -2.3).
_HEADLINE_NUM = re.compile(r"(?:(?<![\w.])([\-−+])|\b(minus|negative)\s+)?(\d[\d,]*(?:\.\d+)?)\s*(%|[kmbt](?![a-z]))?", re.I)


def _scaled(digits: str, unit: str | None) -> float:
    return float(digits.replace(",", "")) * _SCALE.get((unit or "").lower(), 1)


def clean_actual(raw: str, headlines: list[str]) -> str | None:
    """The AI's number, checked against the headlines it read. Returns it tidied ("−2.3" -> "-2.3"),
    or None when no headline states that number (so it isn't saved and the next scan tries again).
    The sign is taken from the headlines: a small model sometimes garbles or drops a minus sign
    (e.g. "}2.3" for "-2.3")."""
    m = _AI_NUM.search(raw or "")
    if not m:
        return None
    ai_sign = {"−": "-"}.get(m.group(1), m.group(1))
    garbled = bool(raw[:m.start()].strip()) and not ai_sign  # junk where a sign would be
    value = _scaled(m.group(2), m.group(3))
    signs = set()
    for h in headlines:
        for hm in _HEADLINE_NUM.finditer(h):
            if abs(_scaled(hm.group(3), hm.group(4)) - value) <= abs(value) * 1e-9:
                neg = hm.group(1) in ("-", "−") or bool(hm.group(2))
                signs.add("-" if neg else "+")
    if not signs:
        return None
    if len(signs) == 1:
        sign = signs.pop()
    elif not garbled:
        sign = "-" if ai_sign == "-" else "+"
    else:
        return None  # both 2.3 and -2.3 appear and the AI's sign is unreadable: don't guess
    unit = (m.group(3) or "").upper() if m.group(3) != "%" else "%"
    shown = "-" if sign == "-" else ("+" if ai_sign == "+" else "")
    return f"{shown}{m.group(2)}{unit}"


def valid(r: dict) -> bool:
    """A saved result fit to show. Results the AI read from headlines must be a clean number (older
    versions saved the AI's text as typed, e.g. "}2.3"); those are looked up again."""
    if r.get("status") != "final":
        return False
    if (r.get("source") or "").startswith("News headlines"):
        return bool(_CLEAN.match(r.get("actual") or ""))
    return True


def compare(actual: str | None, forecast: str | None) -> str:
    """'above', 'below' or 'in line' with the forecast; 'unknown' when either isn't a number."""
    a, f = number(actual), number(forecast)
    if a is None or f is None:
        return "unknown"
    tol = max(abs(f) * 0.005, 1e-9)
    return "in line" if abs(a - f) <= tol else "above" if a > f else "below"


# ---------------------------------------------------------------- which events are due

def _released_at(e: dict) -> datetime:
    d = date.fromisoformat(e["date"])
    m = re.match(r"(\d{1,2}):(\d{2})\s*([AP]M)", e.get("time_et") or "", re.I)
    if m:
        h = int(m.group(1)) % 12 + (12 if m.group(3).upper() == "PM" else 0)
        return datetime.combine(d, datetime.min.time()).replace(hour=h, minute=int(m.group(2)), tzinfo=ET)
    hm = EARNINGS_REPORTED if e.get("category") == "earnings" else (16, 0)
    return datetime.combine(d, datetime.min.time()).replace(hour=hm[0], minute=hm[1], tzinfo=ET)


def due(events: list[dict], now: datetime | None = None) -> list[dict]:
    """Released events from the last week still without a final result, newest first."""
    now = now or datetime.now(ET)
    have = load()
    oldest = (now.date() - timedelta(days=LOOKBACK_DAYS)).isoformat()
    out = []
    for e in events:
        if e.get("source") not in ("econ-feed", "yfinance") or e["date"] < oldest:
            continue
        if e.get("importance") == "low" and e.get("category") != "earnings":  # Fed speeches: no number to look up
            continue
        if now < _released_at(e) + RELEASE_DELAY:
            continue
        r = have.get(event_key(e)) or {}
        if valid(r) or (r.get("status") != "final" and r.get("attempts", 0) >= MAX_ATTEMPTS):
            continue
        out.append(e)
    return sorted(out, key=_released_at, reverse=True)


def attach(events: list[dict]) -> list[dict]:
    """Calendar events with their `result` (when one has been found)."""
    have = load()
    out = []
    for e in events:
        r = have.get(event_key(e))
        if not r and e.get("actual"):  # the calendar feed had the number itself
            r = feed_result(e)
        out.append({**e, "result": r} if r and valid(r) else e)
    return out


def feed_result(e: dict) -> dict:
    return {"status": "final", "actual": e["actual"], "forecast": e.get("forecast") or None,
            "previous": e.get("previous") or None, "vs_forecast": compare(e["actual"], e.get("forecast")),
            "summary": "", "source": "Calendar feed", "found_at": datetime.now(ET).isoformat()}


def result_text(r: dict | None) -> str:
    """One line for the AI's prompts: 'actual +0.6% vs forecast +0.3% (above forecast). ...'"""
    if not r:
        return ""
    vs = r.get("vs_forecast")
    txt = f"actual {r['actual']}" + (f" vs forecast {r['forecast']}" if r.get("forecast") else "")
    if vs and vs != "unknown":
        txt += f" ({vs} forecast)" if vs != "in line" else " (in line)"
    if r.get("summary"):
        txt += f". {r['summary']}"
    return txt


# ---------------------------------------------------------------- earnings (Yahoo Finance)

def _earnings_row(sym: str, d: date):
    import yfinance as yf

    from .yahoo import LOCK

    with LOCK:  # one yfinance call at a time (see yahoo.py)
        df = yf.Ticker(sym).get_earnings_dates(limit=8)
    if df is None or df.empty:
        return None
    for ts, row in df.iterrows():
        when = ts.tz_convert(ET) if getattr(ts, "tzinfo", None) else ts
        if abs((when.date() - d).days) <= 1:
            return row
    return None


def fill_earnings(events: list[dict], now: datetime | None = None) -> int:
    """Reported EPS versus the estimate for earnings that have come out. Returns how many were found."""
    n = 0
    for e in due(events, now):
        if e.get("category") != "earnings":
            continue
        sym = e.get("symbol") or e["title"].split()[0]
        key = event_key(e)
        try:
            row = _earnings_row(sym, date.fromisoformat(e["date"]))
        except Exception as exc:
            log.warning("earnings result lookup failed for %s: %s", sym, exc)
            continue
        rep = None if row is None else row.get("Reported EPS")
        if rep is None or rep != rep:  # NaN: not reported yet
            prev = load().get(key) or {}
            _save(key, {**prev, "status": "pending", "attempts": prev.get("attempts", 0) + 1,
                        "checked_at": datetime.now(ET).isoformat()})
            continue
        est = row.get("EPS Estimate")
        est = None if est is None or est != est else float(est)
        surprise = row.get("Surprise(%)")
        surprise = None if surprise is None or surprise != surprise else round(float(surprise), 1)
        actual, forecast = f"EPS ${float(rep):.2f}", (f"EPS ${est:.2f}" if est is not None else None)
        _save(key, {"status": "final", "actual": actual, "forecast": forecast, "previous": None,
                    "vs_forecast": compare(str(rep), str(est)) if est is not None else "unknown",
                    "surprise_pct": surprise,
                    "summary": (f"Earnings surprise {surprise:+.1f}% versus the estimate." if surprise is not None else ""),
                    "source": "Yahoo Finance", "found_at": datetime.now(ET).isoformat()})
        n += 1
    return n


# ---------------------------------------------------------------- economic releases (headlines + AI)

class ReleaseResult(BaseModel):
    found: bool = Field(description="true only if a headline states this release's actual reported number")
    actual: str = Field(description="the reported number exactly as stated, with its unit (e.g. '+0.6%', '227K'); empty if not found")
    vs_forecast: Literal["above", "below", "in line", "unknown"] = Field(description="actual compared with the forecast")
    summary: str = Field(description="one sentence: what came out and what it means for SPY; empty if not found")
    quote: str = Field(default="", description="the headline that states the number, copied exactly; empty if not found")


SYSTEM_RESULT = (
    "You read news headlines and pull out the actual reported number of one US economic release. "
    "Report only a number a headline clearly states for THIS release and THIS period (not the forecast, "
    "not the previous reading, not another country or another report). If no headline states it, "
    "set found to false. Never guess. Reply with JSON only."
)


RETRY_NOTE = ("\n\nYour previous answer gave actual = {bad!r}, which is not a number from the headlines. "
              "Give the number exactly as a headline writes it, with its sign and unit (e.g. '2.3', '-2.3', "
              "'+0.6%', '227K'), and copy that headline into quote.")


def _from_quote(quote: str, titles: list[str], e: dict) -> str | None:
    """The number from the headline the AI quoted, when its `actual` was garbled: only if the quote
    really is one of the headlines and holds one number that isn't the forecast, previous or a year."""
    q = " ".join((quote or "").lower().split())
    if not q or not any(q in " ".join(t.lower().split()) for t in titles):
        return None
    skip = {number(e.get("forecast")), number(e.get("previous"))}
    nums = {m.group(0).strip() for m in _HEADLINE_NUM.finditer(quote)
            if not re.fullmatch(r"(19|20)\d\d", m.group(3)) and _scaled(m.group(3), m.group(4)) not in skip}
    return clean_actual(nums.pop(), titles) if len(nums) == 1 else None


async def find_release(e: dict, collect=None) -> dict:
    """One AI call: the reported number of an economic release, from headlines since it came out."""
    from . import llm, news_sources

    collect = collect or news_sources.google_news
    released = _released_at(e)
    month = released.strftime("%B %Y")
    try:
        items = await asyncio.to_thread(collect, f"{e['title']} {month}", 4)
    except Exception as exc:
        log.warning("headline search failed for %s: %s", e["title"], exc)
        items = []
    after = released - timedelta(minutes=5)
    items = [i for i in items if not i.get("published") or i["published"] >= after][:15]
    if not items:
        return {"status": "pending", "reason": "no headlines about the release yet"}
    lines = "\n".join(f"- {i['title']}" + (f" ({i['source']})" if i.get("source") else "") for i in items)
    prompt = (f"Release: {e['title']} (US), {released:%A %B %d, %Y}"
              + (f" at {e['time_et']}" if e.get("time_et") else "") + "\n"
              + (f"Forecast: {e['forecast']}\n" if e.get("forecast") else "")
              + (f"Previous: {e['previous']}\n" if e.get("previous") else "")
              + f"\nHeadlines since the release:\n{lines}\n\nWhat was the actual reported number?")
    r = await llm.structured(SYSTEM_RESULT, prompt, ReleaseResult)
    if not r.found or not r.actual.strip():
        return {"status": "pending", "reason": "the headlines don't state the number yet"}
    titles = [i["title"] for i in items]
    actual = clean_actual(r.actual, titles) or _from_quote(r.quote, titles, e)
    if not actual:  # a small model sometimes garbles the number ("}"): ask once more, saying what went wrong
        log.info("%s: the AI's number %r isn't in the headlines; asking again", e["title"], r.actual)
        try:
            r2 = await llm.structured(SYSTEM_RESULT, prompt + RETRY_NOTE.format(bad=r.actual), ReleaseResult)
        except Exception as exc:
            log.warning("%s: asking again failed: %s", e["title"], exc)
            r2 = None
        if r2 and r2.found:
            r = r2 if r2.summary.strip() else r2.model_copy(update={"summary": r.summary})
            actual = clean_actual(r2.actual, titles) or _from_quote(r2.quote, titles, e)
    if not actual:
        log.warning("%s: the AI's number %r isn't in the headlines; not saved (the next full scan tries again)",
                    e["title"], r.actual)
        return {"status": "pending", "reason": "the number the AI gave isn't in the headlines"}
    vs = compare(actual, e.get("forecast"))
    return {"status": "final", "actual": actual, "forecast": e.get("forecast") or None,
            "previous": e.get("previous") or None, "vs_forecast": vs if vs != "unknown" else r.vs_forecast,
            "summary": r.summary.strip(), "source": "News headlines (read by the AI)",
            "headlines": [{"title": i["title"], "url": i.get("url")} for i in items[:3]],
            "found_at": datetime.now(ET).isoformat()}


async def fill_releases(events: list[dict], now: datetime | None = None, collect=None) -> int:
    """During a full scan: find the numbers of released economic events that don't have one yet."""
    n = 0
    todo = [e for e in due(events, now) if e.get("category") != "earnings"][:MAX_PER_SCAN]
    for e in todo:
        key = event_key(e)
        if e.get("actual"):  # the feed has it
            _save(key, feed_result(e))
            n += 1
            continue
        try:
            r = await find_release(e, collect)
        except Exception as exc:
            log.warning("finding the result of %s failed: %s", e["title"], exc)
            r = {"status": "pending", "reason": f"{type(exc).__name__}"}
        prev = load().get(key) or {}
        if r["status"] == "final":
            _save(key, r)
            n += 1
        else:
            _save(key, {**prev, **r, "attempts": prev.get("attempts", 0) + 1, "checked_at": datetime.now(ET).isoformat()})
    return n


async def fill_all(events: list[dict], now: datetime | None = None) -> dict:
    """Earnings (Yahoo) and economic releases (headlines + AI). Returns counts found."""
    earnings = await asyncio.to_thread(fill_earnings, events, now)
    releases = await fill_releases(events, now)
    return {"earnings": earnings, "releases": releases}
