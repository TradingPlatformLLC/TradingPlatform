"""Volatility regime and the market's own expected move: whether options are cheap or expensive.

Direction is only half of an options trade. This module answers the other half:

  Volatility regime
    - implied volatility (VIX) against realized volatility (how much SPY actually moved over the last
      10 and 20 days, annualized). VIX normally sits a few points above realized; well above means
      options are "rich" (selling premium has the edge), at or below means "cheap" (buying is better value).
    - the VIX term structure: VIX9D (next 9 days), VIX (30 days), VIX3M (3 months). Normally upward
      sloping ("contango", calm). When short-dated VIX rises above longer-dated ("backwardation"),
      the market is pricing stress now and moves tend to run bigger.
    - where VIX sits in its 1-year range (0% = the year's low, 100% = the high), and VVIX.

  Straddle expected move
    - the at-the-money SPY straddle (call + put) for the expiry you trade (Settings → What I trade)
      is what the options market is actually charging for the move to that expiry, including any
      scheduled event. It is compared with the VIX-based estimate for the same time left.

All data comes free from Yahoo Finance (^VIX9D, ^VIX3M, ^VVIX and the SPY option chain).
"""

from __future__ import annotations

import logging
import math
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .config import settings
from .market_calendar import is_trading_day, market_close

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")

CACHE_SECONDS = 300
FAMILY = ("^VIX9D", "^VIX3M", "^VVIX")
_CACHE: dict = {}

RICH_SPREAD = 4.0     # VIX this many points above 20-day realized volatility: options are rich
CHEAP_SPREAD = 0.0    # VIX at or below realized volatility: options are cheap
CONTANGO = 0.90       # VIX / VIX3M below this: calm, normal curve
BACKWARDATION = 1.00  # above this: short-dated fear is higher than longer-dated
EVENT_PREMIUM = 1.20  # straddle at least 20% above the VIX-based move: something specific is priced in


# ---------------------------------------------------------------- data

def _cached(key: str, force: bool, fn):
    hit = _CACHE.get(key)
    if hit and not force and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    try:
        val = fn()
    except Exception as exc:
        log.warning("%s download failed: %s", key, exc)
        return hit[1] if hit else None
    _CACHE[key] = (time.time(), val)
    return val


def _history(symbol: str) -> pd.Series:
    import yfinance as yf

    from .yahoo import LOCK

    with LOCK:  # one yfinance call at a time (see yahoo.py)
        df = yf.Ticker(symbol).history(period="1y", interval="1d", auto_adjust=False)
    if df is None or df.empty:
        raise RuntimeError(f"no data for {symbol}")
    s = df["Close"].dropna()
    s.index = pd.to_datetime(s.index).tz_localize(None)
    return s


def _demo_family(vix: pd.Series) -> dict[str, pd.Series]:
    rng = np.random.default_rng(5)
    v = vix.iloc[-260:]
    return {"^VIX9D": v * (0.93 + rng.normal(0, 0.02, len(v))), "^VIX3M": v * 1.12 + 0.8,
            "^VVIX": pd.Series(85 + rng.normal(0, 6, len(v)), index=v.index)}


def vix_family(vix: pd.DataFrame, force: bool = False) -> dict[str, pd.Series]:
    if settings.demo_mode:
        return _demo_family(vix["Close"])
    out = {}
    for sym in FAMILY:
        s = _cached(sym, force, lambda sym=sym: _history(sym))
        if s is not None and not s.empty:
            out[sym] = s
    return out


# ---------------------------------------------------------------- volatility regime

def realized_vol(close: pd.Series, days: int) -> float | None:
    """Annualized standard deviation of daily log returns over the last `days` sessions, in % (VIX units)."""
    r = np.log(close / close.shift(1)).dropna().iloc[-days:]
    if len(r) < max(5, days // 2):
        return None
    return round(float(r.std(ddof=1) * math.sqrt(252) * 100), 1)


def _last(s: pd.Series | None) -> float | None:
    return None if s is None or s.empty else round(float(s.iloc[-1]), 2)


def regime(spy: pd.DataFrame, vix: pd.DataFrame, family: dict[str, pd.Series] | None = None) -> dict | None:
    """The volatility regime from SPY's daily closes, VIX and (when available) VIX9D, VIX3M and VVIX."""
    if vix is None or vix.empty or spy is None or len(spy) < 25:
        return None
    family = family or {}
    v = float(vix["Close"].iloc[-1])
    rv10, rv20 = realized_vol(spy["Close"], 10), realized_vol(spy["Close"], 20)
    year = vix["Close"].iloc[-252:]
    lo, hi = float(year.min()), float(year.max())
    rank = round((v - lo) / (hi - lo) * 100) if hi > lo else None
    v9, v3m, vv = _last(family.get("^VIX9D")), _last(family.get("^VIX3M")), _last(family.get("^VVIX"))

    spread = round(v - rv20, 1) if rv20 is not None else None
    if spread is None:
        premium = "unknown"
    elif spread >= RICH_SPREAD:
        premium = "rich"
    elif spread <= CHEAP_SPREAD:
        premium = "cheap"
    else:
        premium = "fair"

    term_ratio = round(v / v3m, 3) if v3m else None
    if term_ratio is None:
        term = "unknown"
    elif term_ratio > BACKWARDATION:
        term = "backwardation"
    elif term_ratio < CONTANGO:
        term = "contango"
    else:
        term = "flat"
    near_ratio = round(v9 / v, 3) if v9 else None

    notes = []
    if rv20 is not None:
        notes.append(f"VIX {v:.1f} vs SPY's realized volatility {rv20:.1f} (20 days)"
                     + (f" / {rv10:.1f} (10 days)" if rv10 is not None else "")
                     + f": options are {premium} ({spread:+.1f} points; normal is about +2 to +4).")
    if term_ratio is not None:
        notes.append({"contango": "Term structure in contango (VIX below VIX3M): a calm, normal regime.",
                      "flat": "Term structure flat: the market is less relaxed than usual.",
                      "backwardation": "Term structure INVERTED (VIX above VIX3M): stress now – moves tend to run "
                                       "bigger and faster."}[term] + f" VIX/VIX3M {term_ratio:.2f}.")
    if near_ratio is not None and near_ratio >= 1.05:
        notes.append(f"VIX9D {v9:.1f} is above VIX: the next week is priced hotter than the month – usually a "
                     "scheduled event (CPI, FOMC, jobs) or fresh stress.")
    if rank is not None:
        notes.append(f"VIX is at {rank}% of its 1-year range ({lo:.1f}–{hi:.1f}).")
    if vv is not None and vv >= 110:
        notes.append(f"VVIX {vv:.0f}: volatility of volatility is high – VIX itself can jump.")

    if term == "backwardation":
        posture = ("Stress regime: expect bigger moves than usual. Avoid short premium without defined risk; "
                   "debit spreads and long options hold up better; size smaller.")
    elif premium == "rich":
        posture = ("Options cost more than SPY's recent moves justify: selling premium has the statistical edge "
                   "(credit spreads, iron condors outside the expected move), with defined risk.")
    elif premium == "cheap":
        posture = ("Options are cheap next to SPY's recent moves: buying premium (debit spreads, long calls/puts) "
                   "is relatively good value; selling premium pays little for the risk.")
    elif premium == "fair":
        posture = "Options are fairly priced: no strong edge in buying or selling premium – let direction and levels decide."
    else:
        posture = ""
    return {"vix": round(v, 2), "vix9d": v9, "vix3m": v3m, "vvix": vv, "rv10": rv10, "rv20": rv20,
            "iv_rv_spread": spread, "premium": premium, "vix_rank": rank, "vix_range_1y": [round(lo, 2), round(hi, 2)],
            "term_ratio": term_ratio, "term": term, "near_ratio": near_ratio, "posture": posture, "notes": notes}


# ---------------------------------------------------------------- straddle expected move

def _session_left(now: datetime) -> float:
    """Share of today's session still ahead (1 before the open, 0 after the close or on a closed day)."""
    d = now.date()
    if not is_trading_day(d):
        return 0.0
    h, m = market_close(d)
    open_ = now.replace(hour=9, minute=30, second=0, microsecond=0)
    close = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if now <= open_:
        return 1.0
    if now >= close:
        return 0.0
    return (close - now).total_seconds() / (close - open_).total_seconds()


def time_left(expiry: date, now: datetime) -> float:
    """Trading days until `expiry`'s close: today's remaining share plus each full session after it."""
    t = _session_left(now) if expiry >= now.date() else 0.0
    d = now.date() + timedelta(days=1)
    while d <= expiry:
        if is_trading_day(d):
            t += 1
        d += timedelta(days=1)
    return round(t, 3)


def pick_expiry(expiries: list[str], style: str, now: datetime) -> str | None:
    """The expiry that matches how you trade: 0DTE today's (or the next one once today's has closed),
    1-2 DTE the first one after today, weekly the one nearest 5 trading days out (3 to 7)."""
    dates = sorted(date.fromisoformat(e) for e in expiries)
    live = [d for d in dates if time_left(d, now) > 0]
    if not live:
        return None
    if style == "0dte":
        pick = live[0]
    elif style == "weekly":
        pick = min(live, key=lambda d: (abs(time_left(d, now) - 5), d))
    else:
        later = [d for d in live if d > now.date()]
        pick = later[0] if later else live[0]
    return pick.isoformat()


def _price(row) -> tuple[float | None, str]:
    bid, ask, last = (float(row.get(k) or 0) for k in ("bid", "ask", "lastPrice"))
    if bid > 0 and ask > 0 and ask >= bid:
        return (bid + ask) / 2, "mid"
    return (last, "last") if last > 0 else (None, "none")


def straddle(calls: pd.DataFrame, puts: pd.DataFrame, spot: float) -> dict | None:
    """The at-the-money straddle: the strike nearest SPY's price that has both a call and a put."""
    strikes = sorted(set(calls["strike"]) & set(puts["strike"]), key=lambda k: abs(k - spot))
    for k in strikes[:3]:
        c = calls[calls["strike"] == k].iloc[0]
        p = puts[puts["strike"] == k].iloc[0]
        (cp, cs), (pp, ps) = _price(c), _price(p)
        if cp is None or pp is None:
            continue
        ivs = [float(x) for x in (c.get("impliedVolatility"), p.get("impliedVolatility")) if x and x == x and x > 0.001]
        return {"strike": float(k), "call": round(cp, 2), "put": round(pp, 2), "price": round(cp + pp, 2),
                "priced_by": "mid" if cs == ps == "mid" else "last",
                "iv": round(sum(ivs) / len(ivs) * 100, 1) if ivs else None}
    return None


def _chain(expiry: str | None, style: str, now: datetime):
    import yfinance as yf

    from .yahoo import LOCK

    with LOCK:
        t = yf.Ticker(settings.ticker)
        exp = expiry or pick_expiry(list(t.options), style, now)
        if not exp:
            raise RuntimeError("no open SPY expiries")
        ch = t.option_chain(exp)
    return exp, ch.calls, ch.puts


def expected_move(spot: float, vix: float | None, style: str, now: datetime | None = None,
                  force: bool = False, chain=None) -> dict | None:
    """The market's expected move to your expiry (ATM straddle), next to the VIX-based estimate."""
    now = now or datetime.now(ET)
    if settings.demo_mode and chain is None:
        exp = pick_expiry([(now.date() + timedelta(days=i)).isoformat() for i in range(10)], style, now)
        t = time_left(date.fromisoformat(exp), now)
        vm = spot * (vix or 16) / 100 * math.sqrt(max(t, 0.05) / 252)
        s = {"strike": round(spot), "price": round(vm * 1.1, 2), "call": round(vm * 0.56, 2),
             "put": round(vm * 0.54, 2), "priced_by": "demo", "iv": round((vix or 16) * 1.05, 1)}
        exp_data = (exp, s)
    else:
        def load():
            exp, calls, puts = chain(style, now) if chain else _chain(None, style, now)
            return exp, straddle(calls, puts, spot)
        exp_data = _cached(f"straddle:{style}", force, load) if chain is None else load()
    if not exp_data or not exp_data[1]:
        return None
    exp, s = exp_data
    t = time_left(date.fromisoformat(exp), now)
    move = s["price"]
    vix_move = round(spot * vix / 100 * math.sqrt(max(t, 0.05) / 252), 2) if vix else None
    ratio = round(move / vix_move, 2) if vix_move else None
    if ratio is None:
        verdict = ""
    elif ratio >= EVENT_PREMIUM:
        verdict = "above the VIX estimate – an event or extra risk is priced into this expiry"
    elif ratio <= 0.8:
        verdict = "below the VIX estimate – the market expects a quieter move than VIX suggests"
    else:
        verdict = "in line with the VIX estimate"
    d = date.fromisoformat(exp)
    return {"expiry": exp, "dte": (d - now.date()).days, "time_left_days": t, "style": style, **s,
            "move": round(move, 2), "move_pct": round(move / spot * 100, 2),
            "range": [round(spot - move, 2), round(spot + move, 2)], "spot": round(spot, 2),
            "vix_move": vix_move, "ratio": ratio, "verdict": verdict,
            "stale": s["priced_by"] == "last" and _session_left(now) in (0.0, 1.0)}


def summary_lines(vol: dict | None, straddle: dict | None) -> list[str]:
    """Plain lines for the AI's prompts (daily briefing and Ask AI)."""
    out = []
    if vol:
        out.append(f"VOLATILITY REGIME: options are {vol['premium'].upper()}; term structure {vol['term']}. "
                   + " ".join(vol["notes"]) + (f" Posture: {vol['posture']}" if vol.get("posture") else ""))
    if straddle:
        s = straddle
        out.append(f"MARKET'S EXPECTED MOVE to the {s['expiry']} expiry ({s['time_left_days']:.2f} trading days left), "
                   f"from the {s['strike']:g} straddle ({'bid/ask midpoint' if s['priced_by'] == 'mid' else 'last trades' if s['priced_by'] == 'last' else 'sample'}): "
                   f"±${s['move']:.2f} (±{s['move_pct']:.2f}%), range {s['range'][0]:.2f}–{s['range'][1]:.2f}"
                   + (f"; the VIX-based estimate for the same time is ±${s['vix_move']:.2f}, so the straddle is {s['verdict']}"
                      if s.get("vix_move") else "") + (". (Prices are from the last session – they refresh after the open.)" if s.get("stale") else "."))
    return out
