"""Volatility regime (options cheap or expensive) and the straddle expected move."""

import math
from datetime import date, datetime

import numpy as np
import pandas as pd

from backend import volatility
from backend.volatility import ET


def frame(closes):
    idx = pd.bdate_range(end="2026-12-15", periods=len(closes))
    return pd.DataFrame({"Close": closes}, index=idx)


def spy_with_daily_vol(pct, n=60):
    rng = np.random.default_rng(1)
    r = rng.normal(0, pct / 100, n)
    r = (r - r.mean()) / r.std(ddof=1) * pct / 100  # exactly that daily volatility
    return frame(600 * np.exp(np.cumsum(r)))


def test_realized_vol_is_annualized_like_vix():
    spy = spy_with_daily_vol(1.0)
    assert abs(volatility.realized_vol(spy["Close"], 59) - 100 * math.sqrt(252) / 100) < 0.6  # ~15.9


def test_rich_cheap_and_term_structure():
    spy = spy_with_daily_vol(0.6)  # ~9.5 annualized
    fam = {"^VIX3M": pd.Series([18.0]), "^VIX9D": pd.Series([14.0])}
    rich = volatility.regime(spy, frame([14.0] * 260 + [16.0]), fam)
    assert rich["premium"] == "rich" and rich["term"] == "contango" and "selling premium" in rich["posture"]
    cheap = volatility.regime(spy_with_daily_vol(1.5), frame([14.0] * 260 + [16.0]), fam)  # ~24 realized
    assert cheap["premium"] == "cheap" and "buying premium" in cheap["posture"]
    stress = volatility.regime(spy, frame([14.0] * 260 + [30.0]), {"^VIX3M": pd.Series([24.0])})
    assert stress["term"] == "backwardation" and "Stress" in stress["posture"] and stress["vix_rank"] == 100


def test_time_left_and_expiry_choice():
    before_open = datetime(2026, 12, 15, 8, 0, tzinfo=ET)   # Tuesday
    midday = datetime(2026, 12, 15, 12, 45, tzinfo=ET)
    after = datetime(2026, 12, 15, 16, 30, tzinfo=ET)
    assert volatility.time_left(date(2026, 12, 15), before_open) == 1
    assert volatility.time_left(date(2026, 12, 15), midday) == 0.5
    assert volatility.time_left(date(2026, 12, 18), after) == 3
    exps = ["2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23"]
    assert volatility.pick_expiry(exps, "0dte", midday) == "2026-12-15"
    assert volatility.pick_expiry(exps, "0dte", after) == "2026-12-16"      # today's has closed
    assert volatility.pick_expiry(exps, "1-2dte", midday) == "2026-12-16"
    assert volatility.pick_expiry(exps, "weekly", before_open) == "2026-12-21"  # 5 trading days incl. today


def chain(spot=600.0):
    strikes = [598.0, 599.0, 600.0, 601.0, 602.0]
    calls = pd.DataFrame({"strike": strikes, "bid": [3.1, 2.5, 2.0, 1.5, 1.1], "ask": [3.3, 2.7, 2.2, 1.7, 1.3],
                          "lastPrice": [3.2, 2.6, 2.1, 1.6, 1.2], "impliedVolatility": [0.15] * 5})
    puts = pd.DataFrame({"strike": strikes, "bid": [1.0, 1.4, 1.9, 2.4, 3.0], "ask": [1.2, 1.6, 2.1, 2.6, 3.2],
                         "lastPrice": [1.1, 1.5, 2.0, 2.5, 3.1], "impliedVolatility": [0.17] * 5})
    return calls, puts


def test_straddle_uses_the_at_the_money_mid_prices():
    calls, puts = chain()
    s = volatility.straddle(calls, puts, 600.2)
    assert (s["strike"], s["call"], s["put"], s["price"], s["priced_by"], s["iv"]) == (600.0, 2.1, 2.0, 4.1, "mid", 16.0)
    calls["bid"], calls["ask"] = 0.0, 0.0  # before the open: no quotes, use the last trades
    assert volatility.straddle(calls, puts, 600.2)["priced_by"] == "last"


def test_expected_move_against_the_vix_estimate():
    calls, puts = chain()
    now = datetime(2026, 12, 15, 8, 0, tzinfo=ET)
    em = volatility.expected_move(600.0, 16.0, "0dte", now, chain=lambda style, now: ("2026-12-15", calls, puts))
    assert em["move"] == 4.1 and em["range"] == [595.9, 604.1] and em["move_pct"] == 0.68
    assert em["vix_move"] == round(600 * 0.16 / math.sqrt(252), 2)  # ~6.05 for one full day
    assert em["ratio"] < 0.8 and "quieter" in em["verdict"]


def test_summary_lines_for_the_ai():
    spy = spy_with_daily_vol(0.6)
    v = volatility.regime(spy, frame([14.0] * 260 + [16.0]), {"^VIX3M": pd.Series([18.0])})
    calls, puts = chain()
    s = volatility.expected_move(600.0, 16.0, "0dte", datetime(2026, 12, 15, 8, 0, tzinfo=ET),
                                 chain=lambda style, now: ("2026-12-15", calls, puts))
    text = "\n".join(volatility.summary_lines(v, s))
    assert "options are RICH" in text and "±$4.10" in text and "VIX-based estimate" in text
