"""Options positioning estimated from the free SPY option chain (Yahoo Finance).

Market makers ("dealers") sell most of the options the public buys and hedge them by trading SPY. How
they are positioned changes how SPY moves, especially for 0-7 day options:

  Dealer gamma (GEX)
    - Long gamma (positive): to stay hedged dealers sell into rallies and buy dips. That damps moves
      and tends to pin SPY near the strikes with the most open interest.
    - Short gamma (negative): they must buy as SPY rises and sell as it falls, so moves can run
      further and faster.
    Estimated the usual way: the public is assumed to own the calls and the puts, so dealers are
    long the calls' gamma and short the puts'. Gamma comes from Black-Scholes with each strike's
    implied volatility. Shown in dollars of SPY dealers would trade for a 1% move.

  Gamma flip: the SPY price where the total dealer gamma changes sign. Above it, calmer; below it,
    jumpier.
  Call wall / put wall: the strikes above and below SPY with the most call / put gamma. They often act
    as resistance and support for short-dated trading.
  Max pain: the price at which the nearest expiry's options would pay out the least in total.
  Put/call ratio: puts against calls, by open interest and by today's volume.
  Skew: how much more an out-of-the-money put costs than the same-distance call (implied volatility
    points). Higher means more demand for crash protection.

Limits: this is an estimate. Yahoo's open interest is the previous day's (the exchange publishes it
overnight), it can't tell who bought and who sold, and it covers SPY only (not SPX or futures options).
"""

from __future__ import annotations

import logging
import math
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from .config import settings
from .volatility import time_left

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")

CACHE_SECONDS = 600
MAX_DAYS = 7           # expiries within this many calendar days (the 0-7 DTE options this app is for)
MAX_EXPIRIES = 5
STRIKE_RANGE = 0.08    # strikes within 8% of SPY
RATE = 0.04
MIN_T_DAYS = 0.05      # never less than ~20 minutes of a session, so a 0DTE's gamma stays finite
SKEW_DISTANCE = 0.015  # skew: puts and calls 1.5% out of the money
_cache: dict = {}


# ---------------------------------------------------------------- the maths

def bs_gamma(spot: float, strike: float, iv: float, t_years: float) -> float:
    if spot <= 0 or strike <= 0 or iv <= 0 or t_years <= 0:
        return 0.0
    sd = iv * math.sqrt(t_years)
    d1 = (math.log(spot / strike) + (RATE + iv * iv / 2) * t_years) / sd
    return math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi) / (spot * sd)


def _rows(df: pd.DataFrame, side: str, expiry: str, t_years: float, spot: float) -> list[dict]:
    out = []
    lo, hi = spot * (1 - STRIKE_RANGE), spot * (1 + STRIKE_RANGE)
    for r in df.to_dict("records"):
        k = float(r.get("strike") or 0)
        if not lo <= k <= hi:
            continue
        oi = r.get("openInterest")
        oi = float(oi) if oi is not None and oi == oi else 0.0
        vol = r.get("volume")
        vol = float(vol) if vol is not None and vol == vol else 0.0
        iv = r.get("impliedVolatility")
        iv = float(iv) if iv is not None and iv == iv else 0.0
        out.append({"side": side, "expiry": expiry, "strike": k, "oi": oi, "volume": vol, "iv": iv, "t": t_years})
    return out


def _clean_iv(rows: list[dict], spot: float) -> None:
    """Yahoo's implied volatility is sometimes junk (0.00001 or 5.0): use the expiry's at-the-money one."""
    by_exp: dict[str, list[dict]] = {}
    for r in rows:
        by_exp.setdefault(r["expiry"], []).append(r)
    for rs in by_exp.values():
        good = sorted((r for r in rs if 0.03 <= r["iv"] <= 2.5), key=lambda r: abs(r["strike"] - spot))
        atm = sum(r["iv"] for r in good[:4]) / len(good[:4]) if good else 0.18
        for r in rs:
            if not 0.03 <= r["iv"] <= 2.5:
                r["iv"] = atm


def _gex(rows: list[dict], spot: float) -> float:
    """Dealer gamma at `spot`, in dollars of SPY per 1% move (calls +, puts -)."""
    total = 0.0
    for r in rows:
        g = bs_gamma(spot, r["strike"], r["iv"], r["t"]) * r["oi"] * 100 * spot * spot * 0.01
        total += g if r["side"] == "call" else -g
    return total


def _flip(rows: list[dict], spot: float) -> float | None:
    """The price nearest SPY where total dealer gamma changes sign (within ±5%)."""
    grid = [spot * (1 + i / 400) for i in range(-20, 21)]
    vals = [_gex(rows, s) for s in grid]
    best = None
    for (s0, v0), (s1, v1) in zip(zip(grid, vals), zip(grid[1:], vals[1:])):
        if v0 == 0 or (v0 < 0) != (v1 < 0):
            x = s0 if v0 == 0 else s0 + (s1 - s0) * (-v0) / (v1 - v0)
            if best is None or abs(x - spot) < abs(best - spot):
                best = x
    return round(best, 2) if best is not None else None


def max_pain(rows: list[dict]) -> float | None:
    strikes = sorted({r["strike"] for r in rows})
    if not strikes:
        return None

    def pay(p):
        return sum(r["oi"] * (max(0.0, p - r["strike"]) if r["side"] == "call" else max(0.0, r["strike"] - p))
                   for r in rows)
    return min(strikes, key=pay)


def _iv_near(rows: list[dict], side: str, target: float) -> float | None:
    rs = [r for r in rows if r["side"] == side]
    return min(rs, key=lambda r: abs(r["strike"] - target))["iv"] if rs else None


def analyze(chains: list[tuple[str, pd.DataFrame, pd.DataFrame]], spot: float, now: datetime) -> dict | None:
    """`chains`: [(expiry, calls, puts)], nearest first."""
    rows: list[dict] = []
    for exp, calls, puts in chains:
        t = max(time_left(date.fromisoformat(exp), now), MIN_T_DAYS) / 252
        rows += _rows(calls, "call", exp, t, spot) + _rows(puts, "put", exp, t, spot)
    if not rows or sum(r["oi"] for r in rows) <= 0:
        return None
    _clean_iv(rows, spot)
    per: dict[float, dict] = {}
    for r in rows:
        g = bs_gamma(spot, r["strike"], r["iv"], r["t"]) * r["oi"] * 100 * spot * spot * 0.01
        p = per.setdefault(r["strike"], {"strike": r["strike"], "call": 0.0, "put": 0.0, "call_oi": 0.0, "put_oi": 0.0})
        p[r["side"]] += g if r["side"] == "call" else -g
        p[f"{r['side']}_oi"] += r["oi"]
    strikes = sorted(per.values(), key=lambda p: p["strike"])
    for p in strikes:
        p["net"] = p["call"] + p["put"]
    net = sum(p["net"] for p in strikes)
    above = [p for p in strikes if p["strike"] >= spot]
    below = [p for p in strikes if p["strike"] <= spot]
    call_wall = max(above, key=lambda p: p["call"])["strike"] if above else None
    put_wall = min(below, key=lambda p: p["put"])["strike"] if below else None
    magnet = max(strikes, key=lambda p: abs(p["net"]))["strike"]
    flip = _flip(rows, spot)
    first = chains[0][0]
    near = [r for r in rows if r["expiry"] == first]
    c_oi = sum(r["oi"] for r in rows if r["side"] == "call")
    p_oi = sum(r["oi"] for r in rows if r["side"] == "put")
    c_vol = sum(r["volume"] for r in rows if r["side"] == "call")
    p_vol = sum(r["volume"] for r in rows if r["side"] == "put")
    skew_exp = next((e for e, *_ in chains if time_left(date.fromisoformat(e), now) >= 0.5), first)
    sk = [r for r in rows if r["expiry"] == skew_exp]
    put_iv, call_iv = _iv_near(sk, "put", spot * (1 - SKEW_DISTANCE)), _iv_near(sk, "call", spot * (1 + SKEW_DISTANCE))
    regime = "long" if net > 0 else "short"
    out = {
        "spot": round(spot, 2), "expiries": [e for e, *_ in chains],
        "net_gex": round(net), "net_gex_bn": round(net / 1e9, 2), "regime": regime,
        "flip": flip, "above_flip": (spot >= flip) if flip else None,
        "call_wall": call_wall, "put_wall": put_wall, "magnet": magnet,
        "max_pain": max_pain(near), "max_pain_expiry": first,
        "pcr_oi": round(p_oi / c_oi, 2) if c_oi else None,
        "pcr_volume": round(p_vol / c_vol, 2) if c_vol else None,
        "skew": round((put_iv - call_iv) * 100, 1) if put_iv and call_iv else None, "skew_expiry": skew_exp,
        "strikes": [{"strike": p["strike"], "net": round(p["net"]), "call_oi": int(p["call_oi"]), "put_oi": int(p["put_oi"])}
                    for p in strikes if abs(p["strike"] - spot) <= spot * 0.03],
    }
    out["notes"] = notes(out)
    return out


def _bn(x: float) -> str:
    return f"{'+' if x >= 0 else '-'}${abs(x):.1f}B"


def notes(p: dict) -> list[str]:
    n = []
    if p["regime"] == "long":
        n.append(f"Dealers are long gamma (about {_bn(p['net_gex_bn'])} per 1% move): they sell rallies and buy dips, "
                 f"which tends to damp moves and pin SPY near big strikes like {p['magnet']:g}.")
    else:
        n.append(f"Dealers are short gamma (about {_bn(p['net_gex_bn'])} per 1% move): they chase moves, "
                 f"so moves can run further and faster than usual.")
    if p.get("flip"):
        n.append(f"Gamma flip near {p['flip']:.0f}: SPY is {'above' if p['above_flip'] else 'below'} it"
                 + (" (calmer side)." if p["above_flip"] else " (jumpier side)."))
    if p.get("call_wall") and p.get("put_wall"):
        n.append(f"Call wall {p['call_wall']:g} (resistance), put wall {p['put_wall']:g} (support).")
    if p.get("max_pain"):
        n.append(f"Max pain for {p['max_pain_expiry']}: {p['max_pain']:g}.")
    if p.get("pcr_oi") is not None:
        mood = "heavy on puts (hedged / fearful)" if p["pcr_oi"] >= 1.5 else "light on puts (complacent)" if p["pcr_oi"] <= 0.9 else "normal"
        n.append(f"Put/call ratio {p['pcr_oi']:.2f} by open interest"
                 + (f", {p['pcr_volume']:.2f} by today's volume" if p.get("pcr_volume") is not None else "") + f": {mood}.")
    if p.get("skew") is not None:
        n.append(f"Skew: puts {abs(SKEW_DISTANCE) * 100:.1f}% out of the money cost {p['skew']:+.1f} volatility points vs calls"
                 + (" (strong demand for protection)." if p["skew"] >= 6 else " (little demand for protection)." if p["skew"] <= 1.5 else "."))
    return n


# ---------------------------------------------------------------- data

def _demo_chains(spot: float, now: datetime) -> list:
    exps = [d for d in ((now.date() + timedelta(days=i)) for i in range(MAX_DAYS + 1)) if d.weekday() < 5][:MAX_EXPIRIES]
    out = []
    for j, d in enumerate(exps):
        ks = [round(spot) + i for i in range(-40, 41)]

        def oi(k, peak, width, size):
            return int(size * math.exp(-((k - peak) / width) ** 2) + 300)
        calls = pd.DataFrame({"strike": ks, "openInterest": [oi(k, round(spot) + 5, 6, 30000 / (j + 1)) for k in ks],
                              "volume": [oi(k, round(spot) + 2, 4, 20000 / (j + 1)) for k in ks],
                              "impliedVolatility": [0.14 + 0.0005 * max(0, round(spot) - k) for k in ks]})
        puts = pd.DataFrame({"strike": ks, "openInterest": [oi(k, round(spot) - 8, 7, 38000 / (j + 1)) for k in ks],
                             "volume": [oi(k, round(spot) - 3, 5, 26000 / (j + 1)) for k in ks],
                             "impliedVolatility": [0.15 + 0.0012 * max(0, round(spot) - k) for k in ks]})
        out.append((d.isoformat(), calls, puts))
    return out


def _download(now: datetime) -> tuple[list, float | None]:
    import yfinance as yf

    from .yahoo import LOCK

    chains, spot = [], None
    with LOCK:
        t = yf.Ticker(settings.ticker)
        exps = [e for e in t.options
                if 0 <= (date.fromisoformat(e) - now.date()).days <= MAX_DAYS
                and time_left(date.fromisoformat(e), now) > 0][:MAX_EXPIRIES]
        for e in exps:
            ch = t.option_chain(e)
            chains.append((e, ch.calls, ch.puts))
            und = getattr(ch, "underlying", None) or {}
            spot = spot or und.get("regularMarketPrice")
    return chains, spot


def fetch(spot: float | None = None, force: bool = False, now: datetime | None = None) -> dict:
    """The positioning estimate, or {} when the option chain couldn't be read. Cached 10 minutes."""
    now = now or datetime.now(ET)
    if settings.demo_mode:
        s = spot or 680.0
        return {**(analyze(_demo_chains(s, now), s, now) or {}), "fetched_at": now.isoformat(), "source": "demo"}
    hit = _cache.get("data")
    if hit and not force and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    try:
        chains, chain_spot = _download(now)
        s = float(spot or chain_spot or 0)
        data = analyze(chains, s, now) if chains and s > 0 else None
    except Exception as exc:
        log.warning("options positioning failed: %s", exc)
        return hit[1] if hit else {}
    if not data:
        return hit[1] if hit else {}
    data.update(fetched_at=now.isoformat(), source="live")
    _cache["data"] = (time.time(), data)
    return data


def summary_lines(p: dict | None) -> list[str]:
    """For the AI's prompts."""
    if not p or not p.get("notes"):
        return []
    return [f"OPTIONS POSITIONING (estimated from the free SPY option chain, expiries {', '.join(p['expiries'])}; "
            "open interest is the previous day's): " + " ".join(p["notes"])]


def short_line(p: dict | None) -> str | None:
    """One line for the phone notification."""
    if not p or not p.get("regime"):
        return None
    walls = f" · walls {p['put_wall']:g}/{p['call_wall']:g}" if p.get("put_wall") and p.get("call_wall") else ""
    return f"Dealers {p['regime']} gamma" + (f", flip {p['flip']:.0f}" if p.get("flip") else "") + walls


