"""Daily price data for SPY and the VIX (Yahoo Finance via yfinance), with a demo fallback.

Yahoo's daily bar for today can lag the latest trades, and it doesn't include pre-market or
after-hours trading. So each download also pulls today's 1-minute bars: the regular-session ones
bring today's daily bar up to date, and the very latest bar (extended hours included) is kept as
the "quote" shown in the app.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .config import settings

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
_CACHE: dict[str, tuple[float, pd.DataFrame, dict | None]] = {}
CACHE_SECONDS = 300  # SPY quotes refresh every 5 minutes (a quick update always fetches fresh)
OPEN, CLOSE = dtime(9, 30), dtime(16, 0)
SETTLED = dtime(16, 15)  # after this, Yahoo's daily bar holds the official close


def _download(symbol: str, period: str = "2y") -> tuple[pd.DataFrame, dict | None]:
    import yfinance as yf

    t = yf.Ticker(symbol)
    df = t.history(period=period, interval="1d", auto_adjust=False)
    if df is None or df.empty:
        raise RuntimeError(f"no data returned for {symbol}")
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
    df.index = pd.to_datetime(df.index).tz_localize(None)
    try:
        intraday = t.history(period="5d", interval="1m", prepost=True, auto_adjust=False)
    except Exception as exc:  # the daily data alone is still usable
        log.warning("intraday download failed for %s: %s", symbol, exc)
        return df, None
    return apply_intraday(df, intraday)


def _session(ts: pd.Timestamp) -> str:
    t = ts.time()
    return "pre-market" if t < OPEN else "regular" if t < CLOSE else "after-hours"


def apply_intraday(daily: pd.DataFrame, intraday: pd.DataFrame | None,
                   now: datetime | None = None) -> tuple[pd.DataFrame, dict | None]:
    """Bring the last daily bar up to date from 1-minute bars and build the latest quote."""
    if intraday is None or intraday.empty:
        return daily, None
    bars = intraday[["Open", "High", "Low", "Close", "Volume"]].dropna()
    if bars.empty:
        return daily, None
    idx = pd.to_datetime(bars.index)
    bars.index = idx.tz_convert(ET) if idx.tz is not None else idx.tz_localize(ET)
    now = now or datetime.now(ET)

    df = daily.copy()
    last_day = bars.index[-1].date()
    reg = bars[(bars.index.date == last_day) & (bars.index.time >= OPEN) & (bars.index.time < CLOSE)]
    if not reg.empty:
        day = pd.Timestamp(last_day)
        bar = {"Open": float(reg["Open"].iloc[0]), "High": float(reg["High"].max()),
               "Low": float(reg["Low"].min()), "Close": float(reg["Close"].iloc[-1]),
               "Volume": float(reg["Volume"].sum())}
        live = now.date() == last_day and now.time() < SETTLED
        if day in df.index and not live:
            pass  # the session is over: keep Yahoo's official daily bar (grading uses its close)
        elif day in df.index:
            row = df.loc[day]
            bar.update(Open=float(row["Open"]), High=max(bar["High"], float(row["High"])),
                       Low=min(bar["Low"], float(row["Low"])), Volume=max(bar["Volume"], float(row["Volume"])))
            df.loc[day, list(bar)] = list(bar.values())
        elif day > df.index[-1]:
            df.loc[day] = bar
            df = df.sort_index()

    ts, price = bars.index[-1], float(bars["Close"].iloc[-1])
    session = _session(ts) if ts.date() == now.date() else "closed"
    # After-hours trades compare with that day's close; earlier ones with the previous close.
    closes, day0 = df["Close"], pd.Timestamp(ts.date())
    ref = closes[closes.index <= day0] if ts.time() >= CLOSE else closes[closes.index < day0]
    ref_close = float(ref.iloc[-1]) if len(ref) else None
    quote = {
        "price": round(price, 2),
        "time": ts.isoformat(),
        "session": session,
        "ref_close": round(ref_close, 2) if ref_close else None,
        "change_pct": round((price / ref_close - 1) * 100, 2) if ref_close else None,
    }
    return df, quote


def demo_series(symbol: str, days: int = 500, seed: int | None = None) -> pd.DataFrame:
    """A realistic-looking synthetic daily series, used in demo mode and tests."""
    rng = np.random.default_rng(seed if seed is not None else (7 if symbol == "SPY" else 11))
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=days)
    if symbol == "SPY":
        rets = rng.normal(0.0005, 0.009, days)
        close = 480 * np.exp(np.cumsum(rets))
    else:  # VIX: mean-reverting around 16
        v = [16.0]
        for _ in range(days - 1):
            v.append(max(9.0, v[-1] + 0.15 * (16 - v[-1]) + rng.normal(0, 1.1)))
        close = np.array(v)
    spread = np.abs(rng.normal(0, 0.006, days)) * close
    open_ = close * (1 + rng.normal(0, 0.003, days))
    high = np.maximum(open_, close) + spread
    low = np.minimum(open_, close) - spread
    vol = rng.integers(40_000_000, 110_000_000, days)
    return pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Volume": vol}, index=idx)


def get_daily(symbol: str, force: bool = False) -> tuple[pd.DataFrame, str]:
    """Return (dataframe, source) where source is 'live', 'cache' or 'demo'.

    `force` skips the 5-minute cache (used by the quick update)."""
    if settings.demo_mode:
        return demo_series(symbol), "demo"
    hit = _CACHE.get(symbol)
    if hit and not force and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1], "cache"
    try:
        df, quote = _download(symbol)
        _CACHE[symbol] = (time.time(), df, quote)
        return df, "live"
    except Exception as exc:  # network blocked, Yahoo outage, etc.
        log.warning("market data download failed for %s: %s", symbol, exc)
        if hit:
            return hit[1], "cache"
        return demo_series(symbol), "demo"


def latest_quote(symbol: str) -> dict | None:
    """The newest price seen for `symbol` (extended hours included) and when it was fetched."""
    hit = _CACHE.get(symbol)
    if not hit:
        return None
    fetched = datetime.fromtimestamp(hit[0], ET).isoformat()
    return {**hit[2], "fetched_at": fetched} if hit[2] else {"fetched_at": fetched}
