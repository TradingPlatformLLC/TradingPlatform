"""SPY technical analysis: indicators, support/resistance, and a -100..100 technical score.

Everything here is deterministic and works on a plain pandas OHLCV DataFrame, so it can be
unit-tested without network access.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd


# ---------------------------------------------------------------- indicators

def sma(series: pd.Series, n: int) -> pd.Series:
    return series.rolling(n, min_periods=n).mean()


def ema(series: pd.Series, n: int) -> pd.Series:
    return series.ewm(span=n, adjust=False).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.fillna(100.0)  # no losses at all -> RSI 100


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    line = ema(close, fast) - ema(close, slow)
    sig = ema(line, signal)
    return line, sig, line - sig


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    prev_close = df["Close"].shift()
    tr = pd.concat(
        [df["High"] - df["Low"], (df["High"] - prev_close).abs(), (df["Low"] - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def swing_levels(df: pd.DataFrame, lookback: int = 120, window: int = 5, tolerance: float = 0.004):
    """Find swing highs/lows over the lookback period and cluster nearby ones.

    Returns (supports, resistances) relative to the latest close, each a list of
    {"price", "touches"} sorted by distance from price (closest first).
    """
    recent = df.tail(lookback)
    highs, lows = recent["High"].to_numpy(), recent["Low"].to_numpy()
    pivots: list[float] = []
    # exclude the last `window` bars: a pivot needs bars on both sides to be confirmed
    for i in range(window, len(recent) - window):
        if highs[i] == highs[i - window : i + window + 1].max():
            pivots.append(float(highs[i]))
        if lows[i] == lows[i - window : i + window + 1].min():
            pivots.append(float(lows[i]))

    clusters: list[list[float]] = []
    for p in sorted(pivots):
        if clusters and abs(p - np.mean(clusters[-1])) / p <= tolerance:
            clusters[-1].append(p)
        else:
            clusters.append([p])

    close = float(df["Close"].iloc[-1])
    levels = [{"price": round(float(np.mean(c)), 2), "touches": len(c)} for c in clusters]
    supports = sorted([lv for lv in levels if lv["price"] < close], key=lambda lv: close - lv["price"])
    resistances = sorted([lv for lv in levels if lv["price"] >= close], key=lambda lv: lv["price"] - close)
    return supports, resistances


# ---------------------------------------------------------------- scoring

def _clamp(x: float, lo: float = -100.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


@dataclass
class Component:
    name: str
    score: float
    weight: float
    detail: str
    key: str = ""  # stable id used by the learning (trend, momentum, short_term, support_resistance, volatility)
    reasons: list[str] = field(default_factory=list)  # each rule that added or took away points, in plain words


@dataclass
class TechnicalReport:
    price: float
    change_pct: float
    score: float
    label: str
    trend: str
    components: list[Component]
    signals: list[dict]  # {"text", "tone": bullish|bearish|neutral}
    levels: dict
    indicators: dict
    expected_move: dict | None
    history: list[dict] = field(default_factory=list)  # recent closes for the chart

    def to_dict(self) -> dict:
        d = asdict(self)
        d["components"] = [asdict(c) for c in self.components]
        return d


TECH_PARTS = {  # the technical score's parts, as the learning and Score History name them
    "trend": "Trend (moving averages)",
    "momentum": "Momentum (RSI / MACD)",
    "short_term": "Short-term (EMA 9/21, 5-day)",
    "support_resistance": "Support / resistance",
    "volatility": "Volatility (VIX)",
    "breadth": "Leadership & breadth",
}


def label_for(score: float) -> str:
    if score >= 60:
        return "Strong Bullish"
    if score >= 20:
        return "Bullish"
    if score > -20:
        return "Neutral"
    if score > -60:
        return "Bearish"
    return "Strong Bearish"


BREADTH_WEIGHT = 0.15  # Leadership & breadth's starting share of the 120 Sessions score (the learning tunes it)


# The three chart views, each scored on its own bars with the same five parts. The 120-session view is
# the original daily score (used in the overall day score and the learning); 1 Day and 1 Week score the
# 5-minute and 15-minute bars the matching charts show.
FRAMES = {
    "120": {"name": "120 Sessions", "bars": "daily bars", "unit": "day", "ret_bars": 5, "ret_name": "5-day"},
    "5d": {"name": "1 Week", "bars": "15-minute bars", "unit": "15-min bar", "ret_bars": 26, "ret_name": "1-day (26 bars)"},
    "1d": {"name": "1 Day", "bars": "5-minute bars", "unit": "5-min bar", "ret_bars": 12, "ret_name": "1-hour (12 bars)"},
}


def analyze(df: pd.DataFrame, vix: pd.DataFrame | None = None, frame: str = "120",
            context: dict | None = None, breadth: dict | None = None) -> TechnicalReport:
    """Score SPY's technical posture from OHLCV bars (needs ~200+ bars for full detail).

    `frame` picks the bar size ("120" daily, "5d" 15-minute, "1d" 5-minute). For the intraday frames,
    `context` supplies what a single bar can't: prev_close (for the day's change), ref_high/low/close and
    ref_name (the prior session or week, for the prior-range rule and pivots) and ext_high/low and
    ext_name (the period's extremes, in place of the 52-week high/low).

    `breadth` (breadth.fetch()'s readings) adds the sixth part, Leadership & breadth: the biggest SPY
    stocks, the equal-weight S&P 500 and the 2-year yield. None leaves the part out (the intraday charts);
    {} keeps it with weight 0 (no data)."""
    fr = FRAMES[frame]
    intraday = frame != "120"
    if len(df) < 30:
        raise ValueError(f"need at least 30 {fr['bars']} to analyze SPY")

    df = df.copy()
    close = df["Close"]
    df["SMA20"], df["SMA50"], df["SMA200"] = sma(close, 20), sma(close, 50), sma(close, 200)
    df["EMA9"], df["EMA21"] = ema(close, 9), ema(close, 21)
    df["RSI"] = rsi(close)
    df["MACD"], df["MACDsig"], df["MACDhist"] = macd(close)
    df["ATR"] = atr(df)

    last, prev = df.iloc[-1], df.iloc[-2]
    price = float(last["Close"])
    ctx = context or {}
    change_pct = (price / float(ctx.get("prev_close") or prev["Close"]) - 1) * 100
    signals: list[dict] = []

    def sig(text: str, tone: str) -> None:
        signals.append({"text": text, "tone": tone})

    def has(col: str) -> bool:
        return not math.isnan(float(last[col]))

    def pts(x: float) -> str:
        return f"{x:+.0f} pts"

    def total(reasons: list[str], raw: float, final: float) -> list[str]:
        note = f"Total {raw:+.0f}" + (f", capped to {final:+.0f} (scores stay within -100..+100)"
                                       if round(raw) != round(final) else "")
        return reasons + [note]

    # --- 1. Trend: moving-average stack
    trend_pts, trend_parts, trend_why = 0.0, [], []
    for col, p in (("SMA20", 20), ("SMA50", 25), ("SMA200", 35)):
        if has(col):
            above = price > last[col]
            trend_pts += p if above else -p
            trend_parts.append(f"{'above' if above else 'below'} {col} ({last[col]:.2f})")
            trend_why.append(f"Price {price:.2f} is {'above' if above else 'below'} the {col} ({last[col]:.2f}): "
                             f"{pts(p if above else -p)}")
        else:
            trend_why.append(f"{col}: not enough history yet, 0 pts")
    if has("SMA50") and has("SMA200"):
        golden = last["SMA50"] > last["SMA200"]
        trend_pts += 20 if golden else -20
        trend_parts.append("SMA50 > SMA200" if golden else "SMA50 < SMA200")
        trend_why.append(f"SMA50 ({last['SMA50']:.2f}) is {'above' if golden else 'below'} the SMA200 "
                         f"({last['SMA200']:.2f}) – {'golden' if golden else 'death'}-cross alignment: "
                         f"{pts(20 if golden else -20)}")
        crossed_now = (prev["SMA50"] > prev["SMA200"]) != golden
        if crossed_now:
            sig("Golden cross (SMA50 crossed above SMA200)" if golden else "Death cross (SMA50 crossed below SMA200)",
                "bullish" if golden else "bearish")
    if has("SMA200") and (prev["Close"] > prev["SMA200"]) != (price > last["SMA200"]):
        sig("Crossed " + ("above" if price > last["SMA200"] else "below") + f" the 200-{fr['unit']} moving average",
            "bullish" if price > last["SMA200"] else "bearish")
    if has("SMA50") and (prev["Close"] > prev["SMA50"]) != (price > last["SMA50"]):
        sig("Crossed " + ("above" if price > last["SMA50"] else "below") + f" the 50-{fr['unit']} moving average",
            "bullish" if price > last["SMA50"] else "bearish")
    trend_score = _clamp(trend_pts)
    trend_why = total(trend_why, trend_pts, trend_score)

    if trend_score >= 60:
        trend = "Strong uptrend"
    elif trend_score >= 20:
        trend = "Uptrend"
    elif trend_score > -20:
        trend = "Sideways / mixed"
    elif trend_score > -60:
        trend = "Downtrend"
    else:
        trend = "Strong downtrend"

    # --- 2. Momentum: RSI + MACD
    r = float(last["RSI"])
    rsi_pts = _clamp((r - 50) * 2.5, -60, 60)  # 50 -> 0, 74 -> +60, 26 -> -60
    mom_why = [f"RSI(14) is {r:.1f}: (RSI - 50) x 2.5, limited to ±60 = {pts(rsi_pts)}"]
    if r >= 70:
        sig(f"RSI overbought ({r:.0f}) – upside may be stretched", "neutral")
        rsi_pts = 30  # strong but stretched: cap the bullish contribution
        mom_why[0] = f"RSI(14) is {r:.1f}, overbought (70+), so its bullish points are held to {pts(rsi_pts)}"
    elif r <= 30:
        sig(f"RSI oversold ({r:.0f}) – bounce risk for bears", "neutral")
        rsi_pts = -30
        mom_why[0] = f"RSI(14) is {r:.1f}, oversold (30 or less), so its bearish points are held to {pts(rsi_pts)}"
    hist, prev_hist = float(last["MACDhist"]), float(prev["MACDhist"])
    macd_pts = 25 if hist > 0 else -25
    mom_why.append(f"MACD histogram is {hist:+.3f} ({'above' if hist > 0 else 'below'} zero): {pts(macd_pts)}")
    macd_pts += 15 if hist > prev_hist else -15
    before = "yesterday" if not intraday else f"the previous {fr['unit']}"
    mom_why.append(f"MACD histogram is {'rising' if hist > prev_hist else 'falling'} vs {before} "
                   f"({prev_hist:+.3f} -> {hist:+.3f}): {pts(15 if hist > prev_hist else -15)}")
    if (prev_hist <= 0 < hist) or (prev_hist >= 0 > hist):
        sig("MACD " + ("bullish" if hist > 0 else "bearish") + " crossover", "bullish" if hist > 0 else "bearish")
    momentum_score = _clamp(rsi_pts + macd_pts)
    mom_why = total(mom_why, rsi_pts + macd_pts, momentum_score)

    # --- 3. Short-term: EMA9/21 and 5-day return
    st_pts = 0.0
    above9 = price > last["EMA9"]
    st_pts += 30 if above9 else -30
    st_why = [f"Price {price:.2f} is {'above' if above9 else 'below'} the EMA9 ({last['EMA9']:.2f}): "
              f"{pts(30 if above9 else -30)}"]
    up921 = last["EMA9"] > last["EMA21"]
    st_pts += 30 if up921 else -30
    st_why.append(f"EMA9 ({last['EMA9']:.2f}) is {'above' if up921 else 'below'} the EMA21 ({last['EMA21']:.2f}): "
                  f"{pts(30 if up921 else -30)}")
    n = fr["ret_bars"]
    ret5 = (price / float(close.iloc[-n - 1]) - 1) * 100 if len(close) > n + 1 else 0.0
    if not intraday:
        ret_pts = _clamp(ret5 * 15, -40, 40)
        st_why.append(f"5-day return is {ret5:+.2f}%: return x 15, limited to ±40 = {pts(ret_pts)}")
    else:
        # Intraday moves are judged against a normal move of that length (the bars' ATR x sqrt(bars)),
        # so 2 normal moves = ±40.
        normal = float(last["ATR"]) / price * 100 * math.sqrt(n)
        z = ret5 / normal if normal > 0 else 0.0
        ret_pts = _clamp(z * 20, -40, 40)
        st_why.append(f"{fr['ret_name']} return is {ret5:+.2f}% ({z:+.1f}x a normal {fr['ret_name'].split(' ')[0]} "
                      f"move of {normal:.2f}%): x 20, limited to ±40 = {pts(ret_pts)}")
    st_pts += ret_pts
    short_term_score = _clamp(st_pts)
    st_why = total(st_why, st_pts, short_term_score)

    # --- 4. Support / resistance
    supports, resistances = swing_levels(df)
    if intraday and ctx.get("ref_high") is not None:
        prior_high, prior_low, prior_close = float(ctx["ref_high"]), float(ctx["ref_low"]), float(ctx["ref_close"])
    else:
        prior_high, prior_low, prior_close = float(prev["High"]), float(prev["Low"]), float(prev["Close"])
    ref_name = ctx.get("ref_name", "prior-day") if intraday else "prior-day"
    pivot = (prior_high + prior_low + prior_close) / 3
    floor = {
        "pivot": round(pivot, 2),
        "r1": round(2 * pivot - prior_low, 2),
        "s1": round(2 * pivot - prior_high, 2),
        "r2": round(pivot + (prior_high - prior_low), 2),
        "s2": round(pivot - (prior_high - prior_low), 2),
    }
    sr_pts, sr_why = 0.0, []
    atr_val = float(last["ATR"])
    # A level "broken" today: yesterday's close was on one side of it, today's on the other.
    prev_supports, prev_res = swing_levels(df.iloc[:-1])
    broken = [lv for lv in prev_supports if float(prev["Close"]) > lv["price"] > price]
    reclaimed = [lv for lv in prev_res if float(prev["Close"]) < lv["price"] < price]
    if broken:
        major = max(broken, key=lambda lv: lv["touches"])
        sr_pts -= 50 + 10 * min(major["touches"], 3)
        sr_why.append(f"Closed below support at {major['price']:.2f} (tested {major['touches']}x) that held "
                      f"{'yesterday' if not intraday else 'on the previous ' + fr['unit']}: {pts(-(50 + 10 * min(major['touches'], 3)))}")
        sig(f"Broke below support at {major['price']:.2f} ({major['touches']} touch"
            f"{'es' if major['touches'] > 1 else ''})", "bearish")
    if reclaimed:
        major = max(reclaimed, key=lambda lv: lv["touches"])
        sr_pts += 50 + 10 * min(major["touches"], 3)
        sr_why.append(f"Broke out above resistance at {major['price']:.2f} (tested {major['touches']}x): "
                      f"{pts(50 + 10 * min(major['touches'], 3))}")
        sig(f"Broke out above resistance at {major['price']:.2f}", "bullish")
    if price < prior_low:
        sr_pts -= 15
        sr_why.append(f"Price {price:.2f} is below the {ref_name} low ({prior_low:.2f}): {pts(-15)}")
        sig(f"Trading below {ref_name} low ({prior_low:.2f})", "bearish")
    elif price > prior_high:
        sr_pts += 15
        sr_why.append(f"Price {price:.2f} is above the {ref_name} high ({prior_high:.2f}): {pts(15)}")
        sig(f"Trading above {ref_name} high ({prior_high:.2f})", "bullish")
    # Room to run: distance to nearest levels in ATRs
    if supports and resistances and atr_val > 0:
        room_up = (resistances[0]["price"] - price) / atr_val
        room_down = (price - supports[0]["price"]) / atr_val
        room_pts = _clamp((room_up - room_down) * 8, -25, 25)
        sr_pts += room_pts
        sr_why.append(f"Room to run: {room_up:.2f} ATR up to resistance {resistances[0]['price']:.2f} vs "
                      f"{room_down:.2f} ATR down to support {supports[0]['price']:.2f} (ATR {atr_val:.2f}); "
                      f"(up - down) x 8, limited to ±25 = {pts(room_pts)}")
    if intraday and ctx.get("ext_high") is not None:
        high_52w, low_52w, ext = float(ctx["ext_high"]), float(ctx["ext_low"]), ctx.get("ext_name", "period")
        tol = atr_val  # within one bar's normal range of the extreme
    else:
        high_52w, low_52w, ext = float(df["High"].tail(252).max()), float(df["Low"].tail(252).min()), "52-week"
        tol = price * 0.005
    near_high, near_low = price >= high_52w - tol, price <= low_52w + tol
    if near_high and near_low:
        near_high = near_low = False  # range too narrow to say either
    if near_high:
        sr_pts += 20
        sr_why.append(f"At / near the {ext} high ({high_52w:.2f}): {pts(20)}")
        sig(f"At / near {ext} high", "bullish")
    if near_low:
        sr_pts -= 20
        sr_why.append(f"At / near the {ext} low ({low_52w:.2f}): {pts(-20)}")
        sig(f"At / near {ext} low", "bearish")
    sr_score = _clamp(sr_pts)
    if not sr_why:
        sr_why.append(f"No level was broken and price is inside the {ref_name} range: 0 pts")
    sr_why = total(sr_why, sr_pts, sr_score)

    # --- 5. Volatility regime (VIX)
    vix_level = vix_change = None
    vol_score, vol_detail, vol_why = 0.0, "VIX data unavailable", ["No VIX data, so this part is left out (weight 0)"]
    if vix is not None and len(vix) >= 2:
        vix_level = float(vix["Close"].iloc[-1])
        vix_change = (vix_level / float(vix["Close"].iloc[-2]) - 1) * 100
        if vix_level < 14:
            base = 40
        elif vix_level < 18:
            base = 20
        elif vix_level < 22:
            base = -10
        elif vix_level < 28:
            base = -45
        else:
            base = -80
        vol_score = _clamp(base - vix_change * 3)
        band = ("under 14" if vix_level < 14 else "14-18" if vix_level < 18 else "18-22" if vix_level < 22
                else "22-28" if vix_level < 28 else "28 or more")
        vol_why = [f"VIX level {vix_level:.2f} is in the {band} band: base {pts(base)} "
                   "(under 14: +40, 14-18: +20, 18-22: -10, 22-28: -45, 28+: -80)",
                   f"VIX changed {vix_change:+.1f}% from yesterday: -3 x change = {pts(-vix_change * 3)}"]
        vol_why = total(vol_why, base - vix_change * 3, vol_score)
        vol_detail = f"VIX {vix_level:.2f} ({vix_change:+.1f}% d/d)"
        if vix_change >= 10:
            sig(f"VIX spiking {vix_change:+.1f}% – fear rising", "bearish")
        elif vix_change <= -8:
            sig(f"VIX collapsing {vix_change:+.1f}% – fear easing", "bullish")
        if vix_level >= 28:
            sig(f"VIX elevated at {vix_level:.1f} – high-volatility regime", "bearish")

    components = [
        Component("Trend (moving averages)", round(trend_score, 1), 0.30, "; ".join(trend_parts) or "n/a", "trend",
                  trend_why),
        Component("Momentum (RSI / MACD)", round(momentum_score, 1), 0.20,
                  f"RSI {r:.1f}; MACD hist {hist:+.3f} ({'rising' if hist > prev_hist else 'falling'})", "momentum",
                  mom_why),
        Component(f"Short-term (EMA 9/21, {fr['ret_name'].split(' ')[0]})", round(short_term_score, 1), 0.15,
                  f"EMA9 {last['EMA9']:.2f} / EMA21 {last['EMA21']:.2f}; {fr['ret_name'].split(' ')[0]} {ret5:+.2f}%",
                  "short_term",
                  st_why),
        Component("Support / resistance", round(sr_score, 1), 0.20,
                  f"nearest support {supports[0]['price'] if supports else 'n/a'}, "
                  f"nearest resistance {resistances[0]['price'] if resistances else 'n/a'}", "support_resistance",
                  sr_why),
        Component("Volatility (VIX)", round(vol_score, 1), 0.15 if vix_level is not None else 0.0, vol_detail,
                  "volatility", vol_why),
    ]
    if breadth is not None:
        from .breadth import score as breadth_score

        b_score, b_detail, b_why = breadth_score(breadth, change_pct)
        if b_score is not None:  # the other five make room for it: weights still add up to 100%
            for c in components:
                c.weight = round(c.weight * (1 - BREADTH_WEIGHT), 4)
        components.append(Component("Leadership & breadth", b_score or 0.0,
                                    BREADTH_WEIGHT if b_score is not None else 0.0, b_detail, "breadth", b_why))
        if b_score is not None and abs(b_score) >= 50:
            sig(f"Leadership & breadth {'strong' if b_score > 0 else 'weak'} ({b_score:+.0f}): {b_detail}",
                "bullish" if b_score > 0 else "bearish")
    total_w = sum(c.weight for c in components)
    score = round(_clamp(sum(c.score * c.weight for c in components) / total_w), 1)

    expected_move = None
    if vix_level is not None:
        daily = price * vix_level / 100 / math.sqrt(252)
        weekly = price * vix_level / 100 / math.sqrt(52)
        expected_move = {
            "daily": round(daily, 2),
            "daily_range": [round(price - daily, 2), round(price + daily, 2)],
            "weekly": round(weekly, 2),
            "weekly_range": [round(price - weekly, 2), round(price + weekly, 2)],
            "source": "VIX-implied (1 standard deviation)",
        }

    def r2(x):
        return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), 2)

    from .chart_data import to_rows, with_indicators

    history = [] if intraday else to_rows(with_indicators(df[["Open", "High", "Low", "Close", "Volume"]]).tail(120),
                                          "date", fmt=lambda ts: ts.strftime("%Y-%m-%d"))
    for row in history:
        row["close"] = row["c"]  # kept for older callers

    return TechnicalReport(
        price=round(price, 2),
        change_pct=round(change_pct, 2),
        score=score,
        label=label_for(score),
        trend=trend,
        components=components,
        signals=signals,
        levels={
            "supports": supports[:4],
            "resistances": resistances[:4],
            "prior_day_high": round(prior_high, 2),
            "prior_day_low": round(prior_low, 2),
            "session_high": round(float(last["High"]), 2),
            "session_low": round(float(last["Low"]), 2),
            "floor_pivots": floor,
            "high_52w": round(high_52w, 2),
            "low_52w": round(low_52w, 2),
        },
        indicators={
            "sma20": r2(last["SMA20"]), "sma50": r2(last["SMA50"]), "sma200": r2(last["SMA200"]),
            "ema9": r2(last["EMA9"]), "ema21": r2(last["EMA21"]), "rsi14": r2(r),
            "macd": r2(last["MACD"]), "macd_signal": r2(last["MACDsig"]), "macd_hist": round(hist, 3),
            "atr14": r2(atr_val), "vix": r2(vix_level), "vix_change_pct": r2(vix_change),
        },
        expected_move=expected_move,
        history=history,
    )
