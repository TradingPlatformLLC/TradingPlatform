import numpy as np
import pandas as pd
import pytest

from backend.market_data import demo_series
from backend.technicals import analyze, label_for, rsi, swing_levels


def _trend(slope: float, days: int = 300) -> pd.DataFrame:
    idx = pd.bdate_range("2025-01-01", periods=days)
    rng = np.random.default_rng(1)
    close = 400 * np.exp(np.cumsum(np.full(days, slope) + rng.normal(0, 0.002, days)))
    return pd.DataFrame({"Open": close, "High": close * 1.004, "Low": close * 0.996, "Close": close,
                         "Volume": 1_000_000}, index=idx)


def test_uptrend_scores_bullish():
    r = analyze(_trend(0.003))
    assert r.score > 20
    assert "uptrend" in r.trend.lower()


def test_downtrend_scores_bearish():
    r = analyze(_trend(-0.003))
    assert r.score < -20
    assert "downtrend" in r.trend.lower()


def test_score_bounds_and_shape():
    r = analyze(demo_series("SPY"), demo_series("^VIX"))
    assert -100 <= r.score <= 100
    assert all(-100 <= c.score <= 100 for c in r.components)
    assert r.expected_move and r.expected_move["daily"] > 0
    assert len(r.history) == 120
    d = r.to_dict()
    assert d["components"][0]["name"].startswith("Trend")


def test_support_break_detected():
    df = _trend(0.0005, 260).copy()
    # build a clear support shelf then crash through it on the last bar
    df.iloc[-40:-1, df.columns.get_loc("Low")] = df["Close"].iloc[-41] * 0.99
    shelf = float(df["Low"].iloc[-20])
    last = df.index[-1]
    df.loc[last, ["Open", "High", "Low", "Close"]] = [shelf * 0.985, shelf * 0.99, shelf * 0.97, shelf * 0.975]
    r = analyze(df)
    assert any("Broke below support" in s["text"] for s in r.signals)


def test_rsi_range():
    s = rsi(demo_series("SPY")["Close"])
    assert s.between(0, 100).all()


def test_swing_levels_split_around_price():
    df = demo_series("SPY")
    sup, res = swing_levels(df)
    price = df["Close"].iloc[-1]
    assert all(s["price"] < price for s in sup)
    assert all(r["price"] >= price for r in res)


@pytest.mark.parametrize("score,label", [(75, "Strong Bullish"), (30, "Bullish"), (0, "Neutral"),
                                         (-30, "Bearish"), (-80, "Strong Bearish")])
def test_labels(score, label):
    assert label_for(score) == label
