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
_CACHE: dict[str, tuple[float, pd.DataFrame, dict | None, pd.DataFrame | None]] = {}
CACHE_SECONDS = 300  # SPY quotes refresh every 5 minutes (a quick update always fetches fresh)
OPEN, CLOSE = dtime(9, 30), dtime(16, 0)
SETTLED = dtime(16, 15)  # after this, Yahoo's daily bar holds the official close


def _download(symbol: str, period: str = "2y") -> tuple[pd.DataFrame, dict | None, pd.DataFrame | None]:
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
        return df, None, None
    df, quote = apply_intraday(df, intraday)
    return df, quote, normalize_intraday(intraday)


def _session(ts: pd.Timestamp) -> str:
    t = ts.time()
    return "pre-market" if t < OPEN else "regular" if t < CLOSE else "after-hours"


def normalize_intraday(intraday: pd.DataFrame | None) -> pd.DataFrame | None:
    """1-minute bars with a New York time index, or None."""
    if intraday is None or intraday.empty:
        return None
    bars = intraday[["Open", "High", "Low", "Close", "Volume"]].dropna()
    if bars.empty:
        return None
    idx = pd.to_datetime(bars.index)
    bars.index = idx.tz_convert(ET) if idx.tz is not None else idx.tz_localize(ET)
    return bars


def apply_intraday(daily: pd.DataFrame, intraday: pd.DataFrame | None,
                   now: datetime | None = None) -> tuple[pd.DataFrame, dict | None]:
    """Bring the last daily bar up to date from 1-minute bars and build the latest quote."""
    bars = normalize_intraday(intraday)
    if bars is None:
        return daily, None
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


def with_premarket(daily: pd.DataFrame, intraday: pd.DataFrame | None,
                   now: datetime | None = None) -> tuple[pd.DataFrame, dict | None]:
    """Before the open, add a provisional bar for today built from pre-market trading, so the
    technical score reflects where SPY is now rather than yesterday's close.

    Returns (data, info) where info is None if nothing was added. Only used for the technical
    score on screen: grading always uses the official daily bars."""
    bars = normalize_intraday(intraday)
    if bars is None or bars.empty:
        return daily, None
    now = now or datetime.now(ET)
    today = now.date()
    pre = bars[(bars.index.date == today) & (bars.index.time < OPEN)]
    if pre.empty or now.time() >= OPEN or pd.Timestamp(today) in daily.index or pd.Timestamp(today) <= daily.index[-1]:
        return daily, None
    df = daily.copy()
    df.loc[pd.Timestamp(today)] = {"Open": float(pre["Open"].iloc[0]), "High": float(pre["High"].max()),
                                   "Low": float(pre["Low"].min()), "Close": float(pre["Close"].iloc[-1]),
                                   "Volume": float(pre["Volume"].sum())}
    return df.sort_index(), {"session": "pre-market", "price": round(float(pre["Close"].iloc[-1]), 2),
                             "time": pre.index[-1].isoformat()}


def get_daily_now(symbol: str, force: bool = False) -> tuple[pd.DataFrame, str, dict | None]:
    """Like get_daily, plus a provisional pre-market bar for today when there is one."""
    df, src = get_daily(symbol, force)
    hit = _CACHE.get(symbol)
    if src == "demo" or not hit:
        return df, src, None
    df2, info = with_premarket(df, hit[3])
    return df2, src, info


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
        df, quote, intraday = _download(symbol)
        _CACHE[symbol] = (time.time(), df, quote, intraday)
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


def demo_intraday(symbol: str = "SPY", days: int = 5, seed: int = 3) -> pd.DataFrame:
    """Synthetic 1-minute bars (4 AM - 8 PM ET) for the last `days` sessions of the demo series."""
    daily = demo_series(symbol)
    rng = np.random.default_rng(seed)
    frames = []
    for i in range(len(daily) - days, len(daily)):
        day, prev, row = daily.index[i], float(daily["Close"].iloc[i - 1]), daily.iloc[i]
        start = pd.Timestamp(day.date(), tz=ET) + pd.Timedelta(hours=4)
        idx = pd.date_range(start, periods=16 * 60, freq="1min")
        n = len(idx)
        walk = np.cumsum(rng.normal(0, 1, n))
        bridge = walk - np.linspace(0, 1, n) * walk[-1]  # starts and ends at 0
        path = np.linspace(prev, float(row["Close"]), n) + bridge * prev * 0.0004
        reg = (idx.time >= OPEN) & (idx.time < CLOSE)
        vol = np.where(reg, rng.integers(60_000, 260_000, n), rng.integers(500, 9_000, n))
        frames.append(pd.DataFrame({"Open": path, "High": path * 1.0002, "Low": path * 0.9998,
                                    "Close": path, "Volume": vol}, index=idx))
    return pd.concat(frames)


def _clock(ts) -> str:  # "9:35 AM" (strftime's %-I isn't available on Windows)
    return f"{ts.hour % 12 or 12}:{ts.minute:02d} {'AM' if ts.hour < 12 else 'PM'}"


def _md(ts) -> str:  # "Mon 12/14"
    return f"{ts:%a} {ts.month}/{ts.day}"


def _mon_day(ts) -> str:  # "Dec 14"
    return f"{ts:%b} {ts.day}"


def _vwap(day_bars: pd.DataFrame) -> pd.Series:
    """Volume-weighted average price from the open; empty before it."""
    reg = (day_bars.index.time >= OPEN) & (day_bars.index.time < CLOSE)
    typical = (day_bars["High"] + day_bars["Low"] + day_bars["Close"]) / 3
    pv = (typical * day_bars["Volume"]).where(reg, 0).cumsum()
    vol = day_bars["Volume"].where(reg, 0).cumsum()
    return (pv / vol).where(reg & (vol > 0))


def intraday_chart(symbol: str, span: str) -> dict:
    """Candles for the SPY page: span '1d' = latest session in 5-minute candles, pre-market and
    after-hours included; '5d' = last 5 sessions in 15-minute candles, regular hours only.
    Indicators are computed over all 5 days so the first candles already have values."""
    from .chart_data import add_vwap, resample, to_rows, with_indicators

    if settings.demo_mode:
        bars, daily = demo_intraday(symbol), demo_series(symbol)
    else:
        daily, _ = get_daily(symbol)
        hit = _CACHE.get(symbol)
        bars = hit[3] if hit else None
    if bars is None or bars.empty:
        return {"span": span, "rows": [], "prev_close": None}

    regular = (bars.index.time >= OPEN) & (bars.index.time < CLOSE)
    days = sorted(set(bars.index.date))
    last_day = days[-1]
    if span == "1d":
        candles = resample(bars, 5)
        keep_days = [last_day]
    else:
        candles = resample(bars[regular], 15)
        keep_days = days[-5:]
    reg_mask = pd.Series((candles.index.time >= OPEN) & (candles.index.time < CLOSE), index=candles.index)
    candles = with_indicators(add_vwap(candles, reg_mask))
    candles = candles[pd.Series(candles.index.date, index=candles.index).isin(keep_days)]

    rows = to_rows(candles, "t", extra=lambda ts, r: {"day": _md(ts), "ext": not (OPEN <= ts.time() < CLOSE)})

    # Key levels for the latest session (from 1-minute bars, so they're exact).
    today = bars[bars.index.date == last_day]
    today_reg = today[(today.index.time >= OPEN) & (today.index.time < CLOSE)]
    pre = today[today.index.time < OPEN]
    prior = daily[daily.index < pd.Timestamp(keep_days[0])]
    prior_day = daily[daily.index < pd.Timestamp(last_day)]
    r2 = lambda x: round(float(x), 2)  # noqa: E731
    levels = {
        "session_high": r2(today_reg["High"].max()) if len(today_reg) else None,
        "session_low": r2(today_reg["Low"].min()) if len(today_reg) else None,
        "premarket_high": r2(pre["High"].max()) if len(pre) else None,
        "premarket_low": r2(pre["Low"].min()) if len(pre) else None,
        "prior_day_high": r2(prior_day["High"].iloc[-1]) if len(prior_day) else None,
        "prior_day_low": r2(prior_day["Low"].iloc[-1]) if len(prior_day) else None,
        "prior_day_close": r2(prior_day["Close"].iloc[-1]) if len(prior_day) else None,
    }
    if span == "1d":
        title = f"{pd.Timestamp(last_day):%A}, {_mon_day(pd.Timestamp(last_day))}"
    else:
        title = f"{_mon_day(pd.Timestamp(keep_days[0]))} – {_mon_day(pd.Timestamp(keep_days[-1]))}"
    return {"span": span, "title": title, "rows": rows, "levels": levels,
            "interval": "5-min" if span == "1d" else "15-min",
            "prev_close": r2(prior["Close"].iloc[-1]) if len(prior) else None}
