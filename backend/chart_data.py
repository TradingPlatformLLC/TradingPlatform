"""Candles plus indicator overlays for the SPY page's charts, in one shape for every range.

Each row: t (ISO time, intraday) or date (daily), o/h/l/c/v, and the overlays sma20, sma50, sma200,
ema9, ema21, bb_upper/bb_lower (Bollinger 20, 2) and vwap (intraday only). Indicators are computed
on the whole series before trimming, so the first visible bars already have values.
"""

from __future__ import annotations

import math

import pandas as pd

from .technicals import ema, sma

OHLCV = {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}


def _r(x, nd=2):
    if x is None:
        return None
    x = float(x)
    return None if math.isnan(x) else round(x, nd)


def with_indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    c = out["Close"]
    out["sma20"], out["sma50"], out["sma200"] = sma(c, 20), sma(c, 50), sma(c, 200)
    out["ema9"], out["ema21"] = ema(c, 9), ema(c, 21)
    sd = c.rolling(20, min_periods=20).std()
    out["bb_upper"], out["bb_lower"] = out["sma20"] + 2 * sd, out["sma20"] - 2 * sd
    return out


def to_rows(df: pd.DataFrame, time_key: str, fmt=lambda ts: ts.isoformat(), extra=None) -> list[dict]:
    rows = []
    for ts, r in df.iterrows():
        row = {time_key: fmt(ts), "o": _r(r["Open"]), "h": _r(r["High"]), "l": _r(r["Low"]), "c": _r(r["Close"]),
               "v": int(r["Volume"]) if not pd.isna(r["Volume"]) else 0}
        for k in ("sma20", "sma50", "sma200", "ema9", "ema21", "bb_upper", "bb_lower", "vwap"):
            if k in r.index:
                row[k] = _r(r[k])
        if extra:
            row.update(extra(ts, r))
        rows.append(row)
    return rows


def resample(bars: pd.DataFrame, minutes: int) -> pd.DataFrame:
    """Group 1-minute bars into `minutes`-minute candles, per day, without crossing days."""
    out = [g.resample(f"{minutes}min").agg(OHLCV).dropna(subset=["Open"])
           for _, g in bars.groupby(bars.index.date)]
    return pd.concat(out) if out else bars.iloc[:0]


def add_vwap(bars: pd.DataFrame, regular_mask: pd.Series) -> pd.DataFrame:
    """VWAP from each day's open (regular-session bars only)."""
    out = bars.copy()
    typical = (out["High"] + out["Low"] + out["Close"]) / 3
    pv = (typical * out["Volume"]).where(regular_mask, 0)
    vol = out["Volume"].where(regular_mask, 0)
    day = pd.Series(out.index.date, index=out.index)
    cum_pv, cum_v = pv.groupby(day).cumsum(), vol.groupby(day).cumsum()
    out["vwap"] = (cum_pv / cum_v).where(regular_mask & (cum_v > 0))
    return out
