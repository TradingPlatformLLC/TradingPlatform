from datetime import datetime

import pandas as pd
import pytest

from backend import learning, storage
from backend.categories import CATEGORIES
from backend.learning import ET


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)


def cats(**scores):
    return [{"key": c.key, "score": scores.get(c.key, 0), "confidence": 0.8, "headline": ""} for c in CATEGORIES]


def spy_frame(prev_close, close, day="2026-12-15", prev_day="2026-12-14"):
    idx = pd.to_datetime([prev_day, day])
    return pd.DataFrame({"Open": [prev_close, close], "High": [prev_close, close], "Low": [prev_close, close],
                         "Close": [prev_close, close], "Volume": [1, 1]}, index=idx)


def record(day, **scores):
    tech = {"score": 0.0, "price": 600.0, "indicators": {"vix": 15.87}}  # ~1% expected daily move
    return learning.record_prediction({"categories": cats(**scores)}, tech, learning.load_model(),
                                      now=datetime.fromisoformat(f"{day}T08:45:00").replace(tzinfo=ET))


def test_target_day():
    assert learning.target_day(datetime(2026, 12, 15, 8, 45, tzinfo=ET)).isoformat() == "2026-12-15"
    assert learning.target_day(datetime(2026, 12, 15, 17, 0, tzinfo=ET)).isoformat() == "2026-12-16"
    assert learning.target_day(datetime(2026, 12, 24, 17, 0, tzinfo=ET)).isoformat() == "2026-12-28"  # skips Christmas + weekend


def test_actual_score_scale():
    assert learning.actual_score(1.0, 1.0) == 40
    assert learning.actual_score(-3.0, 1.0) == -100
    assert learning.actual_score(0.5, 0.5) == 40


def test_war_news_underestimated_makes_geopolitics_more_bearish():
    record("2026-12-15", geopolitics=-60)
    n = learning.update(spy_frame(600, 582), data_is_real=True,  # -3%: far worse than predicted
                        now=datetime(2026, 12, 16, 9, 0, tzinfo=ET))
    assert n == 1
    m = learning.load_model()["multipliers"]["geopolitics"]
    assert m["neg"] > 1.0 and m["pos"] == 1.0
    pred = storage.load("predictions")[0]
    assert pred["outcome"]["actual_score"] == -100
    assert pred["overall"] > -20 and not pred["outcome"]["direction_hit"]  # called it neutral: a miss
    assert any(a["key"] == "geopolitics" for a in pred["adjustments"])


def test_overrated_bullish_news_counts_less():
    record("2026-12-15", earnings=70)
    learning.update(spy_frame(600, 597), data_is_real=True, now=datetime(2026, 12, 16, 9, 0, tzinfo=ET))
    assert learning.load_model()["multipliers"]["earnings"]["pos"] < 1.0


def test_underrated_bullish_news_counts_more():
    record("2026-12-15", earnings=40)
    learning.update(spy_frame(600, 615), data_is_real=True, now=datetime(2026, 12, 16, 9, 0, tzinfo=ET))
    assert learning.load_model()["multipliers"]["earnings"]["pos"] > 1.0


def test_no_grading_before_close_or_on_sample_data():
    record("2026-12-15", geopolitics=-60)
    assert learning.update(spy_frame(600, 582), data_is_real=True, now=datetime(2026, 12, 15, 15, 0, tzinfo=ET)) == 0
    assert learning.update(spy_frame(600, 582), data_is_real=False, now=datetime(2026, 12, 16, 9, 0, tzinfo=ET)) == 0
    assert learning.load_model()["updates"] == 0


def test_graded_day_is_learned_once_and_kept():
    record("2026-12-15", geopolitics=-60)
    now = datetime(2026, 12, 16, 9, 0, tzinfo=ET)
    learning.update(spy_frame(600, 582), data_is_real=True, now=now)
    assert learning.update(spy_frame(600, 582), data_is_real=True, now=now) == 0
    record("2026-12-15", geopolitics=10)  # rescanning a graded day doesn't overwrite it
    preds = storage.load("predictions")
    assert len(preds) == 1 and preds[0]["categories"][0]["score"] == -60


def test_rescan_replaces_ungraded_prediction():
    record("2026-12-15", geopolitics=-60)
    record("2026-12-15", geopolitics=-10)
    preds = storage.load("predictions")
    assert len(preds) == 1 and preds[0]["categories"][0]["score"] == -10


def test_learned_multipliers_change_the_score():
    base = learning.predict(cats(geopolitics=-50), 0, learning.default_model())[1]
    model = learning.default_model()
    model["multipliers"]["geopolitics"]["neg"] = 1.6
    assert learning.predict(cats(geopolitics=-50), 0, model)[1] < base


def test_demo_simulation_learns_hidden_sensitivities():
    from backend.demo_data import demo_learning_history
    preds, model = demo_learning_history(days=400)
    m = model["multipliers"]
    assert m["geopolitics"]["neg"] > 1.15 and m["earnings"]["pos"] > 1.1 and m["sentiment"]["pos"] < 0.9
    assert learning.stats(preds)["all"]["count"] == 400
