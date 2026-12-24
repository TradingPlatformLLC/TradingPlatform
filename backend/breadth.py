"""Leadership & breadth: is the rally (or the sell-off) carried by the whole market, or by a few giants?

Three readings, each optional (a missing one is left out):

* Leadership – today's % change of the 10 biggest SPY holdings, weighted roughly by their size in SPY.
  SPY is market-cap weighted, so when they move together SPY follows.
* Breadth – RSP, the equal-weight S&P 500 ETF: every stock counts the same, so it shows what the
  typical stock is doing. SPY up while RSP is down = a narrow rally carried by a few names.
* 2-year Treasury yield (the 5-year when Yahoo's 2-year is behind) – the most Fed-sensitive yield: falling = the market expects easier policy
  (bullish for stocks), rising = tighter.

"Today" is the latest price (pre-market included) against the previous session's close, so a morning
scan already sees how the giants trade before the open. The readings feed one part of the 120 Sessions
technical score (technicals.py, key "breadth"), and the learning tunes how much it counts like the others.
"""

from __future__ import annotations

import logging
import math
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .config import settings

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")

# The biggest SPY holdings and their rough weight in SPY (%), for a size-weighted average. The weights
# drift over time; only their relative size matters here.
LEADERS = {"NVDA": 7.0, "MSFT": 6.5, "AAPL": 6.5, "AMZN": 4.0, "GOOGL": 3.8, "META": 3.0, "AVGO": 2.5, "TSLA": 2.0,
           "BRK-B": 1.7, "JPM": 1.5}
NAMES = {"NVDA": "Nvidia", "MSFT": "Microsoft", "AAPL": "Apple", "AMZN": "Amazon", "GOOGL": "Alphabet",
         "META": "Meta", "AVGO": "Broadcom", "TSLA": "Tesla", "BRK-B": "Berkshire Hathaway", "JPM": "JPMorgan Chase"}
EQUAL_WEIGHT = "RSP"
TWO_YEAR = ("2YY=F", "^FVX")  # Yahoo's 2-year yield (CBOT 2-year yield futures, which often go days
# without a trade on Yahoo); the 5-year when it's missing or behind (_pick_yield)
YIELD_NAMES = {"2YY=F": "2-year", "^FVX": "5-year"}
CACHE_SECONDS = 300
_cache: dict = {}


OLD_MINUTES = timedelta(hours=12)  # minute bars this old give way to a newer daily bar
YIELD_MAX_AGE = timedelta(days=4)  # a long weekend


def _pick_yield(ch: dict, today: date) -> str | None:
    """The 2-year yield, unless its latest or previous reading is from an earlier day than the 5-year's:
    then it's stuck, or its change covers several days. None when neither has a recent reading."""
    two, five = (s if s in ch and today - date.fromisoformat(ch[s]["date"]) <= YIELD_MAX_AGE else None for s in TWO_YEAR)
    if two and five and (ch[two]["date"] < ch[five]["date"] or ch[two]["prev_date"] < ch[five]["prev_date"]):
        return five
    return two or five


def _changes(symbols: list[str]) -> dict[str, dict]:
    """{symbol: {"price", "prev_close", "change_pct", "time", "date", "prev_date"}} from Yahoo: the latest price (extended
    hours included) against the close of the session before the latest one. Two batch downloads.

    "The latest session" is today in New York time, or later for a market already trading tomorrow's
    session in the US evening (Tokyo, Hong Kong; futures): its change is against its own previous close."""
    import pandas as pd
    import yfinance as yf

    from .yahoo import LOCK

    with LOCK:
        daily = yf.download(symbols, period="1mo", interval="1d", prepost=False, auto_adjust=False,
                            progress=False, threads=False, group_by="ticker")
        minute = yf.download(symbols, period="2d", interval="1m", prepost=True, auto_adjust=False,
                             progress=False, threads=False, group_by="ticker")
    today = datetime.now(ET).date()
    out = {}
    for s in symbols:
        try:
            d = daily[s]["Close"].dropna() if len(symbols) > 1 else daily["Close"].dropna()
            d.index = pd.to_datetime(d.index)
            ref_day = max(today, d.index[-1].date()) if len(d) else today
            prev = d[[ix.date() < ref_day for ix in d.index]]
            if prev.empty:
                continue
            prev_close = float(prev.iloc[-1])
            last, when, day = float(d.iloc[-1]), None, d.index[-1].date()
            try:
                m = minute[s]["Close"].dropna() if len(symbols) > 1 else minute["Close"].dropna()
            except KeyError:
                m = pd.Series(dtype=float)
            if not m.empty:
                at = pd.Timestamp(m.index[-1])
                aware = at.tz_localize(ET) if at.tzinfo is None else at.tz_convert(ET)
                # Yahoo's minute bars can stop a day early (Treasury yields before mid-morning) while the
                # daily bar already has today's price: then the daily one is the latest
                if not (len(d) and d.index[-1].date() > aware.date() and datetime.now(ET) - aware > OLD_MINUTES):
                    last, when, day = float(m.iloc[-1]), at.isoformat(), aware.date()
            if prev_close > 0 and not math.isnan(last):
                out[s] = {"price": round(last, 3), "prev_close": round(prev_close, 3),
                          "change_pct": round((last / prev_close - 1) * 100, 3), "time": when,
                          "date": day.isoformat(), "prev_date": prev.index[-1].date().isoformat()}
        except Exception as exc:  # one bad symbol doesn't spoil the rest
            log.warning("breadth: no usable data for %s (%s)", s, exc)
    return out


def _demo() -> dict:
    leaders = {"NVDA": 1.2, "MSFT": 0.4, "AAPL": 0.3, "AMZN": -0.2, "GOOGL": 0.6, "META": 0.9, "AVGO": 1.5,
               "TSLA": -0.8, "BRK-B": 0.1, "JPM": -0.3}
    prices = {"NVDA": 181.4, "MSFT": 492.3, "AAPL": 271.9, "AMZN": 228.6, "GOOGL": 301.2, "META": 664.8,
              "AVGO": 352.7, "TSLA": 436.1, "BRK-B": 498.5, "JPM": 312.4}
    return {"leaders": leaders,
            "quotes": {s_: {"price": prices[s_], "change_pct": c, "prev_close": round(prices[s_] / (1 + c / 100), 2)}
                       for s_, c in leaders.items()},
            "rsp_change_pct": 0.15, "yield_name": "2-year", "yield": 3.95, "yield_change_bp": -3.0,
            "fetched_at": datetime.now(ET).isoformat(), "source": "demo"}


def fetch(force: bool = False) -> dict:
    """The raw readings ({} when nothing could be downloaded), cached for 5 minutes. With them, the
    holdings' names and rough weights for the dashboard's list."""
    data = _fetch(force)
    return {**data, "names": NAMES, "weights": LEADERS} if data else data


def _fetch(force: bool) -> dict:
    if settings.demo_mode:
        return _demo()
    hit = _cache.get("data")
    if hit and not force and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    try:
        ch = _changes([*LEADERS, EQUAL_WEIGHT, *TWO_YEAR])
    except Exception as exc:
        log.warning("breadth download failed: %s", exc)
        return hit[1] if hit else {}
    data: dict = {"leaders": {s: ch[s]["change_pct"] for s in LEADERS if s in ch},
                  "quotes": {s: ch[s] for s in LEADERS if s in ch},  # price, prev close, % (dashboard list)
                  "fetched_at": datetime.now(ET).isoformat(), "source": "live"}
    if EQUAL_WEIGHT in ch:
        data["rsp_change_pct"] = ch[EQUAL_WEIGHT]["change_pct"]
    y = _pick_yield(ch, datetime.now(ET).date())
    if y:  # quoted in percent (3.95 = 3.95%): the change in basis points
        data.update(yield_name=YIELD_NAMES[y], **{"yield": ch[y]["price"]},
                    yield_change_bp=round((ch[y]["price"] - ch[y]["prev_close"]) * 100, 1))
    _cache["data"] = (time.time(), data)
    return data


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def score(data: dict | None, spy_change_pct: float) -> tuple[float | None, str, list[str]]:
    """(score -100..100 or None when there's no reading, detail line, reasons) from fetch()'s data."""
    data = data or {}
    pts, parts, why = 0.0, [], []
    used = False
    leaders = data.get("leaders") or {}
    if len(leaders) >= 4:
        used = True
        w = {s: LEADERS[s] for s in leaders}
        lead = sum(leaders[s] * w[s] for s in leaders) / sum(w.values())
        up = sum(1 for v in leaders.values() if v > 0)
        lp = _clamp(lead * 30, -45, 45)
        pts += lp
        best = max(leaders, key=leaders.get)
        worst = min(leaders, key=leaders.get)
        parts.append(f"top {len(leaders)}: {lead:+.2f}% ({up} up)")
        why.append(f"The {len(leaders)} biggest SPY stocks are {lead:+.2f}% on average (size-weighted), {up} of "
                   f"{len(leaders)} up – best {best} {leaders[best]:+.2f}%, worst {worst} {leaders[worst]:+.2f}%: "
                   f"x 30, limited to ±45 = {lp:+.0f} pts")
    rsp = data.get("rsp_change_pct")
    if rsp is not None:
        used = True
        bp = _clamp(rsp * 25, -30, 30)
        pts += bp
        parts.append(f"equal-weight (RSP) {rsp:+.2f}%")
        why.append(f"The equal-weight S&P 500 (RSP, the typical stock) is {rsp:+.2f}%: x 25, limited to ±30 "
                   f"= {bp:+.0f} pts")
        if spy_change_pct > 0.2 and rsp < spy_change_pct - 0.4:
            pts -= 10
            why.append(f"Narrow rally: SPY {spy_change_pct:+.2f}% but the typical stock only {rsp:+.2f}% – "
                       "carried by a few big names, easier to fade: -10 pts")
        elif spy_change_pct < -0.2 and rsp > spy_change_pct + 0.4:
            pts += 10
            why.append(f"Narrow sell-off: SPY {spy_change_pct:+.2f}% but the typical stock only {rsp:+.2f}% – "
                       "the selling is in a few big names, the broad market holds up: +10 pts")
    dy = data.get("yield_change_bp")
    if dy is not None:
        used = True
        yp = _clamp(-dy * 2.5, -25, 25)
        pts += yp
        name = data.get("yield_name", "2-year")
        parts.append(f"{name} yield {dy:+.0f} bp")
        why.append(f"The {name} Treasury yield is {data.get('yield', 0):.2f}% ({dy:+.1f} bp today): "
                   f"{'falling yields = easier Fed expectations, good for stocks' if dy < 0 else 'rising yields = tighter Fed expectations, a headwind' if dy > 0 else 'unchanged'}; "
                   f"-2.5 x change, limited to ±25 = {yp:+.0f} pts")
    if not used:
        return None, "data unavailable", ["No data for the biggest stocks, RSP or Treasury yields, so this part "
                                          "is left out (weight 0)"]
    final = _clamp(pts, -100, 100)
    why.append(f"Total {pts:+.0f}" + (f", capped to {final:+.0f}" if round(pts) != round(final) else ""))
    return round(final, 1), "; ".join(parts), why


def summary_line(data: dict | None) -> str | None:
    """One line for the AI's briefing."""
    data = data or {}
    leaders = data.get("leaders") or {}
    bits = []
    if leaders:
        bits.append("biggest SPY stocks today: " + ", ".join(f"{s} {v:+.2f}%" for s, v in leaders.items()))
    if data.get("rsp_change_pct") is not None:
        bits.append(f"equal-weight S&P 500 (RSP) {data['rsp_change_pct']:+.2f}%")
    if data.get("yield_change_bp") is not None:
        bits.append(f"{data.get('yield_name', '2-year')} Treasury yield {data.get('yield', 0):.2f}% "
                    f"({data['yield_change_bp']:+.1f} bp)")
    return ("Leadership & breadth: " + "; ".join(bits) + ".") if bits else None
