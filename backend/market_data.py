"""Daily price data for SPY and the VIX (Yahoo Finance via yfinance), with a demo fallback."""

from __future__ import annotations

import logging
import time

import numpy as np
import pandas as pd

from .config import settings

log = logging.getLogger(__name__)
_CACHE: dict[str, tuple[float, pd.DataFrame]] = {}
CACHE_SECONDS = 300  # SPY quotes refresh every 5 minutes


def _download(symbol: str, period: str = "2y") -> pd.DataFrame:
    import yfinance as yf

    df = yf.Ticker(symbol).history(period=period, interval="1d", auto_adjust=False)
    if df is None or df.empty:
        raise RuntimeError(f"no data returned for {symbol}")
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
    df.index = pd.to_datetime(df.index).tz_localize(None)
    return df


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


def get_daily(symbol: str) -> tuple[pd.DataFrame, str]:
    """Return (dataframe, source) where source is 'live', 'cache' or 'demo'."""
    if settings.demo_mode:
        return demo_series(symbol), "demo"
    hit = _CACHE.get(symbol)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1], "cache"
    try:
        df = _download(symbol)
        _CACHE[symbol] = (time.time(), df)
        return df, "live"
    except Exception as exc:  # network blocked, Yahoo outage, etc.
        log.warning("market data download failed for %s: %s", symbol, exc)
        if hit:
            return hit[1], "cache"
        return demo_series(symbol), "demo"
