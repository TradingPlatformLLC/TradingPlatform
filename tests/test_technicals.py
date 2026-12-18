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


def test_leadership_and_breadth_part():
    from backend import breadth
    from backend.technicals import analyze

    df = _breadth_df()
    plain = analyze(df)
    assert "breadth" not in [c.key for c in plain.components]            # intraday charts: not there
    strong = {"leaders": {s: 1.5 for s in breadth.LEADERS}, "rsp_change_pct": 1.0, "yield_name": "2-year",
              "yield": 3.9, "yield_change_bp": -8.0}
    r = analyze(df, breadth=strong)
    part = next(c for c in r.components if c.key == "breadth")
    assert part.score == 90 and part.weight == 0.15                        # leaders 45 + RSP 25 + yield 20
    assert abs(sum(c.weight for c in r.components) - sum(c.weight for c in plain.components) * 0.85 - 0.15) < 1e-3
    weak = analyze(df, breadth={"leaders": {s: -1.0 for s in breadth.LEADERS}, "rsp_change_pct": -0.8})
    assert next(c for c in weak.components if c.key == "breadth").score < -40
    none = analyze(df, breadth={})
    part = next(c for c in none.components if c.key == "breadth")
    assert part.weight == 0 and "left out" in part.reasons[0]
    assert none.score == plain.score                                        # no data: the score is unchanged


def test_narrow_rally_costs_points():
    from backend import breadth
    s, _, why = breadth.score({"rsp_change_pct": -0.3}, spy_change_pct=0.6)
    assert s == round(-0.3 * 25 - 10, 1) and any("Narrow rally" in w for w in why)
    s, _, _ = breadth.score({"yield_change_bp": 10.0}, 0.0)
    assert s == -25                                                         # rising 2-year yield: a headwind


def _breadth_df():
    from backend.market_data import demo_series
    return demo_series("SPY", 300, seed=5)


def test_scores_are_calm_on_random_wiggles_and_strong_on_clear_trends():
    """No more +80 one bar, -70 the next: each rule is graded by distance, not above/below."""
    import numpy as np
    import pandas as pd
    from backend.market_data import demo_series
    from backend.technicals import analyze

    df = demo_series("SPY", 400, seed=9)  # a random walk: no real trend
    readings = [{c.key: c.score for c in analyze(df.iloc[:i]).components} | {"total": analyze(df.iloc[:i]).score}
                for i in range(330, 400)]
    t = pd.DataFrame(readings)
    for k in ("trend", "momentum", "short_term", "support_resistance", "total"):
        assert t[k].diff().abs().max() < 60, k          # was 90-190 points in one step
    assert (t["total"].abs() >= 60).mean() == 0          # a random walk never looks "amazing" or "terrible"

    rng = np.random.default_rng(2)
    idx = pd.bdate_range(end="2026-12-17", periods=300)
    for drift, sign in ((0.0035, 1), (-0.004, -1)):
        c = 600 * np.exp(np.cumsum(rng.normal(drift, 0.006, 300)))
        r = analyze(pd.DataFrame({"Open": c, "High": c * 1.004, "Low": c * 0.996, "Close": c, "Volume": 1e7}, index=idx))
        trend = next(x.score for x in r.components if x.key == "trend")
        assert sign * trend > 60 and sign * r.score > 30
