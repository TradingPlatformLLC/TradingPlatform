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


def record_at(when, **scores):
    tech = {"score": 0.0, "price": 600.0, "indicators": {"vix": 15.87}}
    return learning.record_prediction({"categories": cats(**scores)}, tech, learning.load_model(),
                                      now=datetime.fromisoformat(when).replace(tzinfo=ET))


def test_first_scan_of_the_day_is_the_one_kept():
    record("2026-12-15", geopolitics=-60)
    later = record_at("2026-12-15T11:30:00", geopolitics=-10)
    preds = storage.load("predictions")
    assert len(preds) == 1 and preds[0]["categories"][0]["score"] == -60
    assert later["kept"] and later["scanned_at"].startswith("2026-12-15T08:45")


def test_scans_after_the_close_or_on_closed_days_save_no_prediction():
    evening = record_at("2026-12-15T19:00:00", geopolitics=-60)   # after Tuesday's close
    assert evening["saved"] is False and "closed at 4:00 PM" in evening["reason"]
    at_close = record_at("2026-12-15T16:00:00", geopolitics=-60)
    assert at_close["saved"] is False
    saturday = record_at("2026-12-19T09:00:00", geopolitics=-60)
    assert saturday["saved"] is False and "closed today" in saturday["reason"]
    christmas = record_at("2026-12-25T09:00:00", geopolitics=-60)
    assert christmas["saved"] is False
    assert storage.load("predictions", []) == []
    # the next morning's first scan is the one saved
    first = record_at("2026-12-16T08:30:00", geopolitics=-20)
    record_at("2026-12-16T10:00:00", geopolitics=+40)
    preds = storage.load("predictions")
    assert not first.get("kept") and first["target_date"] == "2026-12-16"
    assert len(preds) == 1 and preds[0]["categories"][0]["score"] == -20
    assert learning.made_on_target_day(preds[0])


def test_old_stand_in_predictions_for_the_next_day_are_removed():
    stand_in = learning.make_prediction({"categories": cats(geopolitics=-60)},
                                        {"score": 0.0, "price": 600.0, "indicators": {}}, learning.load_model(),
                                        datetime(2026, 12, 16, 19, 0, tzinfo=ET))   # old rule: Wednesday evening
    assert stand_in["target_date"] == "2026-12-17"
    storage.save("predictions", [stand_in])
    learning.update(spy_frame(600, 606), data_is_real=True, now=datetime(2026, 12, 17, 8, 0, tzinfo=ET))
    assert storage.load("predictions") == []
    # and a scan on the 17th itself saves the real one
    assert record_at("2026-12-17T08:30:00", geopolitics=10)["target_date"] == "2026-12-17"
    assert len(storage.load("predictions")) == 1


def test_deleting_a_graded_day_rebuilds_the_learning_without_it():
    record("2026-12-14", geopolitics=-60)
    learning.update(spy_frame(600, 582, day="2026-12-14", prev_day="2026-12-11"), data_is_real=True,
                    now=datetime(2026, 12, 14, 17, 0, tzinfo=ET))
    model_one_day = learning.load_model()
    record("2026-12-15", earnings=70)
    learning.update(spy_frame(600, 597), data_is_real=True, now=datetime(2026, 12, 16, 9, 0, tzinfo=ET))
    assert learning.load_model()["updates"] == 2
    out = learning.delete_prediction("2026-12-15")
    assert out == {"deleted": "2026-12-15", "relearned": True}
    rebuilt = learning.load_model()
    assert [p["target_date"] for p in storage.load("predictions")] == ["2026-12-14"]
    assert rebuilt["updates"] == 1
    assert rebuilt["multipliers"] == model_one_day["multipliers"]
    assert rebuilt["multipliers"]["earnings"]["pos"] == 1.0          # what the deleted day taught is gone
    # an ungraded day is just removed
    record("2026-12-16", fed_rates=30)
    assert learning.delete_prediction("2026-12-16") == {"deleted": "2026-12-16", "relearned": False}
    with pytest.raises(KeyError):
        learning.delete_prediction("2026-12-16")


def test_a_reset_is_respected_when_the_learning_is_rebuilt():
    record("2026-12-14", geopolitics=-60)
    learning.update(spy_frame(600, 582, day="2026-12-14", prev_day="2026-12-11"), data_is_real=True,
                    now=datetime(2026, 12, 14, 17, 0, tzinfo=ET))
    learning.reset()
    record("2026-12-15", geopolitics=-60)
    learning.delete_prediction("2026-12-15")
    assert learning.load_model()["updates"] == 0          # the day before the reset isn't brought back


def test_learned_multipliers_change_the_score():
    base = learning.predict(cats(geopolitics=-50), 0, learning.default_model())[1]
    model = learning.default_model()
    model["multipliers"]["geopolitics"]["neg"] = 1.6
    assert learning.predict(cats(geopolitics=-50), 0, model)[1] < base


def test_demo_simulation_learns_hidden_sensitivities():
    """Averaged over a few simulated histories, the learning finds every hidden effect, on the news
    side and the chart side, while effects that don't exist stay near 1."""
    from statistics import mean

    from backend.demo_data import demo_learning_history
    runs = [demo_learning_history(days=400, seed=s)[1] for s in range(4)]
    avg = lambda f: mean(f(m) for m in runs)  # noqa: E731
    assert avg(lambda m: m["multipliers"]["geopolitics"]["neg"]) > 1.15
    assert avg(lambda m: m["multipliers"]["earnings"]["pos"]) > 1.1
    assert avg(lambda m: m["multipliers"]["sentiment"]["pos"]) < 0.92
    # Chart parts are judged against the parts with no hidden effect: the 120 Sessions chart is only one
    # share of the learned chart mix, so all of its parts drift up together to make up for that share.
    part = lambda m, k: (m["tech_multipliers"][k]["pos"] + m["tech_multipliers"][k]["neg"]) / 2  # noqa: E731
    plain = lambda m: mean(part(m, k) for k in ("trend", "short_term", "support_resistance"))  # noqa: E731
    assert avg(lambda m: part(m, "momentum") / plain(m)) > 1.08
    assert avg(lambda m: part(m, "volatility") / plain(m)) < 0.9
    # ...and the chart mix learns that the simulated 1-day chart reads the day best.
    assert avg(lambda m: m["chart_mixes"]["1-2dte"]["1d"]) > avg(lambda m: m["chart_mixes"]["1-2dte"]["5d"]) + 0.2
    assert abs(avg(lambda m: m["multipliers"]["economy"]["pos"]) - 1) < 0.2


def test_prediction_saves_technical_breakdown_and_learns_per_part(tmp_store):
    comps = [{"key": "trend", "name": "Trend", "score": 0.0, "weight": 0.3, "detail": ""},
             {"key": "momentum", "name": "Momentum", "score": 80.0, "weight": 0.2, "detail": "RSI 68"},
             {"key": "volatility", "name": "VIX", "score": -20.0, "weight": 0.15, "detail": ""}]
    tech = {"score": 17.0, "price": 600.0, "components": comps, "trend": "Uptrend",
            "indicators": {"vix": 15.9, "rsi14": 68.0, "macd_hist": 0.4}}
    now = datetime(2026, 12, 15, 8, 45, tzinfo=learning.ET)
    rec = learning.record_prediction({"categories": cats()}, tech, learning.default_model(), now)
    assert [c["key"] for c in rec["tech_components"]] == ["trend", "momentum", "volatility"]
    assert rec["tech_indicators"]["rsi14"] == 68.0 and rec["tech_raw"] == 17.0
    # SPY rallies far more than predicted: the bullish momentum reading should now count for more
    model = learning.default_model()
    rec["outcome"] = {"actual_score": 90.0, "return_pct": 2.0}
    changes = learning.learn(rec, model)
    assert model["tech_multipliers"]["momentum"]["pos"] > 1.0
    assert model["tech_multipliers"]["trend"] == {"pos": 1.0, "neg": 1.0}       # scored 0: no evidence
    assert model["tech_multipliers"]["volatility"]["neg"] < 1.0                # pointed the wrong way
    assert any(c["key"] == "tech:momentum" for c in changes)


def test_old_predictions_without_breakdown_still_learn(tmp_store):
    rec = {"categories": cats(earnings=60), "tech_score": 10.0, "outcome": {"actual_score": 80.0, "return_pct": 1.5},
           "target_date": "2026-12-15"}
    model = learning.default_model()
    learning.learn(rec, model)
    assert model["multipliers"]["earnings"]["pos"] > 1.0
    assert all(m == {"pos": 1.0, "neg": 1.0} for m in model["tech_multipliers"].values())


def test_old_saved_model_gets_technical_weights(tmp_store):
    old = learning.default_model()
    del old["tech_multipliers"]
    storage.save(learning.MODEL_KEY, old)
    assert learning.load_model()["tech_multipliers"]["momentum"] == {"pos": 1.0, "neg": 1.0}


def test_waiting_day_shows_what_it_would_get_if_it_closed_now():
    rec = record("2026-12-15", geopolitics=-60)  # a bearish call
    model_before = learning.load_model()
    snapshot = repr(model_before)
    idx = pd.to_datetime(["2026-12-12", "2026-12-15"])
    spy = pd.DataFrame({"Open": [600, 600], "High": [601, 601], "Low": [590, 590], "Close": [600.0, 594.0],
                        "Volume": [1, 1]}, index=idx)
    now = datetime(2026, 12, 15, 13, 0, tzinfo=ET)
    v = learning.preview(rec, spy, {"time": now.isoformat(), "price": 594.0, "session": "regular"}, model_before, now)
    assert v["source"] == "regular" and v["return_pct"] == -1.0 and v["actual_score"] < 0
    assert v["error"] == round(v["actual_score"] - rec["overall"], 1)
    assert isinstance(v["adjustments"], list)
    assert repr(model_before) == snapshot  # a preview never changes the weights
    assert storage.load("model") is None  # and nothing saved
    assert storage.load("predictions")[0]["outcome"] is None

    # before the open, the pre-market price is used
    pre = spy.iloc[:1]
    early = datetime(2026, 12, 15, 8, 0, tzinfo=ET)
    v = learning.preview(rec, pre, {"time": early.isoformat(), "price": 597.0, "session": "pre-market"}, model_before, early)
    assert v["source"] == "pre-market" and v["return_pct"] == -0.5
    # the evening before, there is nothing to preview yet
    eve = datetime(2026, 12, 14, 19, 0, tzinfo=ET)
    assert learning.preview(rec, pre, {"time": eve.isoformat(), "price": 599.0, "session": "after-hours"},
                            model_before, eve) is None


def test_prediction_saves_each_charts_breakdown():
    comp = {"key": "trend", "name": "Trend (moving averages)", "score": -40.0, "weight": 0.3, "detail": "d",
            "reasons": ["Price is below the SMA20: -20 pts", "Total -40"]}
    frames = {"1d": {"score": 12.0, "label": "Neutral", "trend": "Sideways / mixed", "price": 600.0,
                     "as_of": "2026-12-15T08:40:00-05:00", "components": [comp], "indicators": {"rsi14": 55.0}},
              "5d": None}
    tech = {"score": -10.0, "price": 600.0, "indicators": {"vix": 15.87}, "components": [comp], "frames": frames}
    rec = learning.record_prediction({"categories": cats(geopolitics=-30)}, tech, learning.load_model(),
                                     now=datetime.fromisoformat("2026-12-15T08:45:00").replace(tzinfo=ET))
    saved = storage.load("predictions")[0]
    assert set(saved["tech_frames"]) == {"1d"} and saved["tech_frames"]["1d"]["score"] == 12.0
    assert saved["tech_frames"]["1d"]["components"][0]["reasons"][0].startswith("Price is below")
    assert saved["tech_frames"]["1d"]["indicators"]["rsi14"] == 55.0 and rec["tech_raw"] == -10.0


def test_each_chart_score_is_graded_at_its_own_horizon():
    comp = {"key": "trend", "name": "Trend", "score": -40.0, "weight": 0.3, "detail": ""}
    frames = {"1d": {"score": 30.0, "components": [comp]}, "5d": {"score": -50.0, "components": [comp]}}
    tech = {"score": -10.0, "price": 600.0, "indicators": {"vix": 15.87}, "components": [comp], "frames": frames}
    learning.record_prediction({"categories": cats(geopolitics=-30)}, tech, learning.load_model(),
                               now=datetime.fromisoformat("2026-12-14T08:45:00").replace(tzinfo=ET))
    days = pd.bdate_range("2026-12-11", periods=7)  # Fri 12-11 ... Mon 12-21
    closes = [600, 603, 601, 598, 595, 590, 588]   # up on 12-14, then down all week
    spy = pd.DataFrame({"Close": closes, "Open": closes, "High": closes, "Low": closes, "Volume": 1}, index=days)

    learning.update(spy, data_is_real=True, now=datetime(2026, 12, 15, 9, 0, tzinfo=ET))
    g = storage.load("predictions")[0]["chart_grades"]
    assert g["1d"]["hit"] and g["1d"]["return_pct"] == 0.5  # bullish 1-day reading, SPY rose that day
    assert "120" in g and "5d" not in g                       # the week isn't over yet
    learning.update(spy, data_is_real=True, now=datetime(2026, 12, 18, 17, 0, tzinfo=ET))
    g = storage.load("predictions")[0]["chart_grades"]
    assert g["5d"]["end_date"] == "2026-12-18" and g["5d"]["hit"]  # bearish week call, SPY fell 12-11 -> 12-18
    assert g["5d"]["return_pct"] == round((590 / 600 - 1) * 100, 2)
    st = learning.stats(storage.load("predictions"))["charts"]
    assert st["5d"]["count"] == 1 and st["1d"]["hit_rate"] == 100.0


def bars(rows, start="2026-12-14"):
    """Daily SPY bars from (open, close) pairs on consecutive trading days."""
    from backend.market_calendar import is_trading_day

    days, d = [], pd.Timestamp(start)
    while len(days) < len(rows):
        if is_trading_day(d.date()):
            days.append(d)
        d += pd.Timedelta(days=1)
    return pd.DataFrame({"Open": [o for o, _ in rows], "High": [max(r) for r in rows], "Low": [min(r) for r in rows],
                         "Close": [c for _, c in rows], "Volume": [1] * len(rows)}, index=pd.DatetimeIndex(days))


def test_0dte_is_graded_open_to_close():
    from backend import user_settings
    user_settings.update({"trade_style": "0dte"})
    record("2026-12-15", earnings=70)
    rec = storage.load("predictions")[0]
    assert rec["horizon"] == "0dte"
    # gapped up 1% overnight, then fell 0.5% from the open: a bearish day for a 0DTE trader
    out = learning.grade(rec, bars([(600, 600), (606, 603)]), datetime(2026, 12, 15, 17, 0, tzinfo=ET))
    assert out["prev_close"] == 606 and out["return_pct"] == pytest.approx(-0.5, abs=0.01)
    assert out["actual_score"] < 0 and out["horizon"] == "0dte"
    # the same bars graded close-to-close (1-2 DTE) are bullish
    out = learning.grade({**rec, "horizon": "1-2dte"}, bars([(600, 600), (606, 603)]),
                         datetime(2026, 12, 15, 17, 0, tzinfo=ET))
    assert out["prev_close"] == 600 and out["actual_score"] > 0


def test_weekly_waits_for_five_trading_days():
    from backend import user_settings
    user_settings.update({"trade_style": "weekly"})
    record("2026-12-15", earnings=70)
    rec = storage.load("predictions")[0]
    spy = bars([(600, 600), (600, 601), (601, 602), (602, 603), (603, 604), (604, 606)])
    assert learning.grade(rec, spy.iloc[:5], datetime(2026, 12, 22, 9, 0, tzinfo=ET)) is None  # only 4 days in
    out = learning.grade(rec, spy, datetime(2026, 12, 23, 9, 0, tzinfo=ET))
    assert out["days"] == 5 and out["close"] == 606 and out["end_date"] == spy.index[-1].date().isoformat()
    # a 1% move over a week is smaller in expected moves than in one day (expected move x sqrt 5)
    assert out["actual_score"] == pytest.approx(learning.actual_score(1.0, rec["expected_move_pct"] * 5 ** 0.5), abs=0.2)
    # the waiting card counts the days done
    v = learning.preview(rec, spy.iloc[:4], None, learning.load_model(), datetime(2026, 12, 18, 12, 0, tzinfo=ET))
    assert v["days_done"] == 3


def test_chart_mix_moves_toward_the_chart_that_was_right_for_that_style_only():
    model = learning.default_model()
    comps = [{"key": "trend", "name": "Trend", "score": -40.0, "weight": 1.0, "detail": ""}]
    rec = {"categories": cats(), "tech_score": -40.0, "tech_raw": -40.0, "tech_components": comps,
           "tech_frames": {"1d": {"score": 60.0}, "5d": {"score": -30.0}}, "horizon": "0dte", "overall": 0.0,
           "target_date": "2026-12-15",
           "outcome": {"actual_score": 60.0, "return_pct": 1.5}}
    before = dict(model["chart_mixes"]["0dte"])
    weekly = dict(model["chart_mixes"]["weekly"])
    changes = learning.learn(rec, model)
    after = model["chart_mixes"]["0dte"]
    assert after["1d"] > before["1d"] and after["120"] < before["120"]  # the 1-day chart called the rally
    assert model["chart_mixes"]["weekly"] == weekly                     # other styles keep their own mix
    assert any(c["key"] == "chart_mix" and "0DTE" in c["text"] for c in changes)
    assert sum(after.values()) == pytest.approx(1.0, abs=0.01)


def test_predict_uses_the_chart_mix_of_the_chosen_style():
    model = learning.default_model()
    frames = {"1d": 80.0, "5d": -80.0}
    _, zero = learning.predict(cats(), 0.0, model, None, frames, "0dte")   # leans on 1 Day
    _, week = learning.predict(cats(), 0.0, model, None, frames, "weekly")  # leans on 1 Week
    assert zero > 0 > week


def record_at_time(when, price, **scores):
    tech = {"score": 0.0, "price": price, "indicators": {"vix": 15.87}}
    brief = {"categories": [{**c, "published_times": ["2026-12-15T13:00:00+00:00", "2026-12-15T15:10:00+00:00"]}
                            for c in cats(**scores)]}
    return learning.record_prediction(brief, tech, learning.load_model(),
                                      now=datetime.fromisoformat(when).replace(tzinfo=ET))


def test_scan_timing_separates_forecasts_from_reactions():
    pre = record_at_time("2026-12-15T08:45:00", 600, geopolitics=-60)
    assert pre["timing"] == {"kind": "pre-open", "minutes_after_open": None, "session_left": 1.0}
    late = learning.make_prediction({"categories": cats()}, {"score": 0.0, "price": 600, "indicators": {}},
                                    learning.load_model(), datetime(2026, 12, 15, 11, 0, tzinfo=ET))
    assert late["timing"]["kind"] == "after-open" and late["timing"]["minutes_after_open"] == 90
    # headlines published at 8:00 and 10:10 ET: one of the two came out after the open
    assert pre["categories"][0]["news_times"] == {"count": 2, "after_open": 1, "newest": "2026-12-15T15:10:00+00:00"}


def test_a_late_scan_is_judged_on_the_move_after_it():
    # scanned at 11:00 with SPY already down 2% (588); it closed at 582: only -1% came after the scan
    storage.save("predictions", [])
    rec = learning.make_prediction({"categories": cats(geopolitics=-60)},
                                   {"score": 0.0, "price": 588.0, "indicators": {"vix": 15.87}},
                                   learning.load_model(), datetime(2026, 12, 15, 11, 0, tzinfo=ET))
    storage.save("predictions", [rec])
    learning.update(spy_frame(600, 582), data_is_real=True, now=datetime(2026, 12, 16, 9, 0, tzinfo=ET))
    rec = storage.load("predictions")[0]
    a = rec["outcome"]["after_scan"]
    assert a["known_pct"] == -2.0 and a["return_pct"] == pytest.approx(-1.02, abs=0.01)
    assert a["actual_score"] > rec["outcome"]["actual_score"]      # less of the drop is credited to the forecast
    assert rec["adjustments"][0]["key"] == "timing" and "after the open" in rec["adjustments"][0]["text"]
    assert learning.load_model()["log"][-1]["actual"] == a["actual_score"]
    assert rec["component_grades"]["cat:geopolitics"] == {"score": -60, "side": True, "hit": True}
    assert rec["component_grades"]["cat:earnings"]["side"] is False


def test_input_report_finds_the_inputs_that_predict():
    preds = []
    for i in range(14):
        up = i % 2 == 0
        preds.append({"target_date": f"2026-11-{i + 1:02d}", "scanned_at": f"2026-11-{i + 1:02d}T08:45:00-05:00",
                      "categories": [{"key": "geopolitics", "score": 50 if up else -50},     # always right
                                     {"key": "earnings", "score": -50 if up else 50},       # always wrong
                                     {"key": "economy", "score": 5}],                       # never takes a side
                      "news_score": 10, "tech_score": 0, "overall": 10,
                      "outcome": {"actual_score": 30 if up else -30, "return_pct": 0.8 if up else -0.8}})
    rows = {r["key"]: r for r in learning.input_stats(preds)}
    assert rows["cat:geopolitics"]["verdict"] == "predictive" and rows["cat:geopolitics"]["hit_rate"] == 100
    assert rows["cat:earnings"]["verdict"] == "misleading" and rows["cat:earnings"]["corr"] == -1
    assert rows["cat:economy"]["sides"] == 0 and rows["cat:economy"]["verdict"] == "too few days"


def test_news_after_the_scan_is_logged_by_phase():
    record_at_time("2026-12-15T08:45:00", 600)
    watch = {"categories": {"geopolitics": {"items": [
        {"title": "Old news", "published": "2026-12-15T12:00:00+00:00"},          # 7:00 ET, before the scan
        {"title": "Pre-market headline", "published": "2026-12-15T14:10:00+00:00"},  # 9:10 ET
        {"title": "Midday shock", "published": "2026-12-15T17:00:00+00:00"},         # 12:00 ET
        {"title": "After the bell", "published": "2026-12-15T21:30:00+00:00"}]}}}    # 16:30 ET
    now = datetime(2026, 12, 15, 12, 30, tzinfo=ET)
    assert learning.log_later_news(watch, now) == 2
    assert learning.log_later_news(watch, now) == 0      # not logged twice
    later = storage.load("predictions")[0]["later_news"]
    assert [(n["title"], n["phase"]) for n in later] == [("Pre-market headline", "before-open"), ("Midday shock", "session")]


def _tech_with(frames):
    comp = {"key": "trend", "name": "Trend (moving averages)", "score": -40.0, "weight": 0.3, "detail": "", "reasons": []}
    full = {s: {"score": v, "label": "x", "trend": "y", "price": 600.0, "as_of": "t", "components": [comp],
                "indicators": {}} if v is not None else None for s, v in frames.items()}
    return {"score": -10.0, "price": 600.0, "indicators": {"vix": 15.87}, "components": [comp], "frames": full,
            "frames_missing": {s: "Yahoo sent no 1-minute data" for s, v in frames.items() if v is None}}


def scan_at(when, frames, **scores):
    return learning.record_prediction({"categories": cats(**scores)}, _tech_with(frames), learning.load_model(),
                                      now=datetime.fromisoformat(when).replace(tzinfo=ET))


def test_a_later_scan_fills_in_a_missing_chart_score_only():
    first = scan_at("2026-12-15T08:00:00", {"1d": None, "5d": -30.0}, geopolitics=-30)
    assert first["tech_frames_missing"] == {"1d": "Yahoo sent no 1-minute data"}
    later = scan_at("2026-12-15T09:10:00", {"1d": 25.0, "5d": 50.0}, geopolitics=+80)
    assert later["kept"] and later["filled"] == ["1d"]
    saved = storage.load("predictions")[0]
    assert saved["tech_frames"]["1d"]["score"] == 25.0 and saved["tech_frames"]["1d"]["added_after_open"] is False
    assert saved["tech_frames"]["5d"]["score"] == -30.0                       # the first scan's score is kept
    assert saved["categories"][0]["score"] == -30 and saved["overall"] == first["overall"]  # prediction unchanged
    assert saved["tech_frames_missing"] == {}
    assert learning.chart_score(saved, "1d") == 25.0                          # before the open: graded as usual
    assert scan_at("2026-12-15T09:20:00", {"1d": 99.0, "5d": 99.0})["filled"] == []   # nothing left to fill


def test_a_score_filled_in_after_the_open_is_shown_but_not_graded():
    scan_at("2026-12-15T08:00:00", {"1d": None, "5d": None})
    assert scan_at("2026-12-15T11:00:00", {"1d": 40.0, "5d": None})["filled"] == ["1d"]
    saved = storage.load("predictions")[0]
    assert saved["tech_frames"]["1d"]["added_after_open"] is True
    assert learning.chart_score(saved, "1d") is None
    assert "chart:1d" not in learning.component_grades({**saved, "outcome": {"actual_score": 10, "return_pct": 0.3}})
    learning.update(spy_frame(600, 606), data_is_real=True, now=datetime(2026, 12, 16, 9, 0, tzinfo=ET))
    graded = storage.load("predictions")[0]
    assert "1d" not in (graded.get("chart_grades") or {})


def test_a_deleted_day_cannot_come_back_from_an_older_copy():
    record("2026-12-14", geopolitics=-60)
    learning.update(spy_frame(600, 582, day="2026-12-14", prev_day="2026-12-11"), data_is_real=True,
                    now=datetime(2026, 12, 14, 17, 0, tzinfo=ET))
    record("2026-12-15", earnings=40)
    stale = storage.load("predictions")              # e.g. a quick update read the file before the delete
    assert any(e["target_date"] == "2026-12-14" for e in learning.load_model()["log"])
    learning.delete_prediction("2026-12-14", now=datetime(2026, 12, 16, 18, 0, tzinfo=ET))
    learning.save_preds(stale)                        # ...and saved its old copy afterwards
    assert [p["target_date"] for p in learning.load_preds()] == ["2026-12-15"]
    assert [p["target_date"] for p in storage.load("predictions")] == ["2026-12-15"]
    assert not any(e["target_date"] == "2026-12-14" for e in learning.load_model()["log"])  # gone from the log
    assert learning.stats(learning.load_preds())["all"]["count"] == 0    # no graded day left in the stats


def test_a_new_scan_after_deleting_today_is_saved():
    record_at("2026-12-16T08:30:00", geopolitics=-60)
    learning.delete_prediction("2026-12-16", now=datetime(2026, 12, 16, 9, 0, tzinfo=ET))
    assert learning.load_preds() == []
    record_at("2026-12-16T09:15:00", geopolitics=20)  # made after the delete: a fresh prediction
    assert [p["categories"][0]["score"] for p in learning.load_preds()] == [20]



def test_predictions_are_saved_only_in_pre_market_or_the_session():
    overnight = record_at("2026-12-15T03:59:00", geopolitics=-60)
    assert overnight["saved"] is False and "overnight" in overnight["reason"]
    assert record_at("2026-12-15T04:00:00", geopolitics=-60)["target_date"] == "2026-12-15"   # pre-market opens


def test_half_days_close_at_1_pm():
    from datetime import date

    from backend.market_calendar import early_close, market_close
    assert early_close(date(2026, 11, 27)) and early_close(date(2026, 12, 24)) and early_close(date(2025, 7, 3))
    assert not early_close(date(2026, 12, 23)) and not early_close(date(2026, 7, 3))   # July 3 2026 is a holiday
    assert market_close(date(2026, 12, 24)) == (13, 0)
    assert record_at("2026-12-24T12:59:00")["target_date"] == "2026-12-24"
    late = learning.prediction_blocked(datetime(2026, 12, 24, 13, 0, tzinfo=ET))
    assert late and "1:00 PM" in late


def test_final_grade_follows_the_setting_and_half_days():
    from datetime import date

    from backend import user_settings
    assert learning.grade_time(date(2026, 12, 16)) == datetime(2026, 12, 16, 16, 15, tzinfo=ET)
    assert learning.grade_time(date(2026, 12, 24)) == datetime(2026, 12, 24, 13, 15, tzinfo=ET)   # half day
    user_settings.update({"grade_after_close_minutes": 60})
    assert learning.grade_time(date(2026, 12, 16)) == datetime(2026, 12, 16, 17, 0, tzinfo=ET)
    record("2026-12-15", geopolitics=-60)
    spy = spy_frame(600, 582)
    assert learning.update(spy, data_is_real=True, now=datetime(2026, 12, 15, 16, 30, tzinfo=ET)) == 0  # too early
    assert learning.update(spy, data_is_real=True, now=datetime(2026, 12, 15, 17, 0, tzinfo=ET)) == 1
    # the next final grade: after today's has passed, the next trading day's
    assert learning._next_grade_time(datetime(2026, 12, 18, 18, 0, tzinfo=ET)) == datetime(2026, 12, 21, 17, 0, tzinfo=ET)


# ---------------------------------------------------------------- surprise news

def _war_at_noon(score=-85, close=582):
    """Bullish earnings in the morning; a war is announced at noon and SPY falls (3% by default)."""
    record("2026-12-15", earnings=60)
    if score is not None:  # None: the plain case, with no late headlines logged
        learning.log_later_news({"categories": {"geopolitics": {"items": [
            {"title": "US announces strikes", "published": "2026-12-15T17:00:00+00:00"}]}}},
            datetime(2026, 12, 15, 12, 30, tzinfo=ET))
        assert [p["target_date"] for p in learning.surprise_due(datetime(2026, 12, 15, 16, 20, tzinfo=ET))] == ["2026-12-15"]
        learning.save_surprise("2026-12-15", {"status": "scored", "score": score, "headline": "War announced"})
    learning.update(spy_frame(600, close), data_is_real=True, now=datetime(2026, 12, 16, 9, 0, tzinfo=ET))
    return storage.load("predictions")[0], learning.load_model()


def test_surprise_news_is_taken_out_before_learning(tmp_path, monkeypatch):
    plain, plain_model = _war_at_noon(score=None)  # no late-news score: learned from the whole move
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path / "b")
    (tmp_path / "b").mkdir()
    rec, model = _war_at_noon(-85)
    o = rec["outcome"]
    # The scoreboard is unchanged: still a big miss.
    assert o["actual_score"] == plain["outcome"]["actual_score"] == -100 and not o["direction_hit"]
    assert rec["overall"] == plain["overall"]
    # The learning only blames the morning for the part the war doesn't explain.
    assert o["surprise"]["explained"] == -85 and o["surprise"]["learned_on"] == -15
    assert rec["adjustments"][0]["key"] == "surprise"
    assert learning.is_surprise_day(rec) and learning.stats([rec])["surprise"]["days"] == 1


def test_morning_inputs_are_not_blamed_for_the_war(tmp_path, monkeypatch):
    _, plain_model = _war_at_noon(score=None, close=588)  # -2%: the war explains almost all of it
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path / "b")
    (tmp_path / "b").mkdir()
    rec, model = _war_at_noon(-85, close=588)
    drop_plain = 1 - plain_model["multipliers"]["earnings"]["pos"]
    drop = 1 - model["multipliers"]["earnings"]["pos"]
    assert drop_plain > 0.05 and abs(drop) < drop_plain / 2


def test_surprise_only_ever_shrinks_the_miss():
    rec = {"surprise": {"status": "scored", "score": -85}}
    assert learning.surprise_explained(rec, 20, -30) == -50        # never more than the miss
    assert learning.surprise_explained(rec, 20, 60) == 0           # late news bearish, SPY beat the call: nothing
    assert learning.surprise_explained({"surprise": {"status": "scored", "score": -10}}, 20, -60) == 0  # minor news
    assert learning.surprise_explained({"surprise": {"status": "failed", "score": None}}, 20, -60) == 0


def test_grading_waits_for_the_late_news_score_but_not_forever():
    record("2026-12-15", earnings=60)
    learning.log_later_news({"categories": {"geopolitics": {"items": [
        {"title": "Midday shock", "published": "2026-12-15T17:00:00+00:00"}]}}},
        datetime(2026, 12, 15, 12, 30, tzinfo=ET))
    spy = spy_frame(600, 582)
    assert learning.update(spy, data_is_real=True, now=datetime(2026, 12, 15, 16, 20, tzinfo=ET)) == 0
    assert learning.update(spy, data_is_real=True, now=datetime(2026, 12, 16, 17, 0, tzinfo=ET)) == 1


def test_a_day_without_late_news_grades_as_before():
    record("2026-12-15", earnings=60)
    assert learning.surprise_due(datetime(2026, 12, 15, 16, 20, tzinfo=ET)) == []
    assert learning.update(spy_frame(600, 582), data_is_real=True, now=datetime(2026, 12, 15, 16, 20, tzinfo=ET)) == 1


def test_surprise_days_are_left_out_of_the_input_report():
    rec, _ = _war_at_noon(-85)
    assert learning.input_stats([rec]) == []


def test_a_full_scan_after_the_close_moves_the_final_grade_earlier(tmp_path, monkeypatch):
    from datetime import datetime as dt
    from backend import storage, user_settings
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    user_settings.update({"grade_after_close_minutes": 120})
    d = dt(2026, 12, 16, tzinfo=learning.ET).date()
    assert learning.grade_time(d) == dt(2026, 12, 16, 18, 0, tzinfo=learning.ET)          # Settings: 2 h after
    assert learning.request_early_grade(dt(2026, 12, 16, 15, 30, tzinfo=learning.ET)) is None  # before the close
    at = learning.request_early_grade(dt(2026, 12, 16, 16, 5, tzinfo=learning.ET))
    assert at == dt(2026, 12, 16, 16, 15, tzinfo=learning.ET)                                # never before close + 15 min
    assert learning.grade_time(d) == at
    learning.request_early_grade(dt(2026, 12, 16, 16, 40, tzinfo=learning.ET))
    assert learning.grade_time(d) == dt(2026, 12, 16, 16, 40, tzinfo=learning.ET)
    assert learning.grade_time(dt(2026, 12, 17, tzinfo=learning.ET).date()) == dt(2026, 12, 17, 18, 0, tzinfo=learning.ET)
    assert learning.request_early_grade(dt(2026, 12, 19, 17, 0, tzinfo=learning.ET)) is None  # Saturday


def test_final_grade_pending_counts_today_from_the_close(tmp_path, monkeypatch):
    from datetime import datetime as dt
    from backend import storage
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    monkeypatch.setattr(learning, "load_preds", lambda: [{"target_date": "2026-12-16"}])
    monkeypatch.setattr(learning, "surprise_due", lambda now=None: [])
    assert not learning.final_grade_pending(dt(2026, 12, 16, 15, 30, tzinfo=learning.ET))   # still open
    assert learning.final_grade_pending(dt(2026, 12, 16, 16, 5, tzinfo=learning.ET))        # closed, not graded
    monkeypatch.setattr(learning, "load_preds", lambda: [{"target_date": "2026-12-16", "outcome": {"x": 1}}])
    assert not learning.final_grade_pending(dt(2026, 12, 16, 19, 0, tzinfo=learning.ET))    # already graded


def test_a_gap_seen_before_the_scan_is_not_credited_to_the_prediction():
    """Pre-market scan with SPY already +1% (680 -> 686.8): the close at 685 is +0.7% on the day but
    -0.26% after the scan. A bullish call is graded on the move it could still be right or wrong about."""
    tech = {"score": 0.0, "price": 686.8, "indicators": {"vix": 15.87}}
    learning.record_prediction({"categories": cats(geopolitics=90, inflation=90)}, tech, learning.load_model(),
                               now=datetime(2026, 12, 15, 8, 0, tzinfo=ET))
    learning.update(spy_frame(680, 685), data_is_real=True, now=datetime(2026, 12, 15, 17, 0, tzinfo=ET))
    p = learning.load_preds()[0]
    o = p["outcome"]
    assert p["overall"] >= 20 and o["return_pct"] > 0           # SPY did close up on the day
    assert o["judged_pct"] < 0 and o["direction_hit"] is False   # but fell after the bullish scan
    assert o["error"] == round(o["judged_score"] - p["overall"], 1)
    assert learning.stats(learning.load_preds())["all"]["hit_rate"] == 0.0


def test_old_grades_are_rejudged_on_reading():
    old = {"target_date": "2026-12-15", "scanned_at": "2026-12-15T08:00:00-05:00", "overall": 40, "categories": [],
           "outcome": {"return_pct": 0.7, "actual_score": 28, "actual_label": "Bullish", "error": -12, "direction_hit": True,
                       "after_scan": {"return_pct": -0.26, "actual_score": -10.4, "known_pct": 1.0, "session_left": 1.0}}}
    storage.save("predictions", [old])
    o = learning.load_preds()[0]["outcome"]
    assert o["direction_hit"] is False and o["judged_score"] == -10.4 and o["error"] == -50.4


def test_chart_grades_start_from_the_price_at_the_scan():
    tech = {"score": 30.0, "price": 606.0, "indicators": {"vix": 15.87},
            "components": [{"key": "trend", "name": "Trend", "score": 30.0, "weight": 1.0, "detail": ""}]}
    learning.record_prediction({"categories": cats(geopolitics=0)}, tech, learning.load_model(),
                               now=datetime(2026, 12, 15, 11, 0, tzinfo=ET))   # SPY already +1% at 11 AM
    learning.update(spy_frame(600, 604), data_is_real=True, now=datetime(2026, 12, 15, 17, 0, tzinfo=ET))
    g = learning.load_preds()[0]["chart_grades"]["120"]
    assert g["from"] == 606.0 and g["return_pct"] < 0 and not g["hit"]   # +0.67% on the day, but down after


def test_vix_part_has_no_cliffs():
    import numpy as np
    from backend.market_data import demo_series
    from backend.technicals import analyze

    df = demo_series("SPY", 300, seed=5)

    def vol(level):
        idx = df.index[-2:]
        vix = pd.DataFrame({"Close": [level, level]}, index=idx)
        return next(c.score for c in analyze(df, vix).components if c.key == "volatility")
    assert abs(vol(17.9) - vol(18.1)) < 3        # was 30 points (+20 -> -10) across 18
    assert vol(12) > vol(16) > vol(20) > vol(25) > vol(30)
    assert np.isclose(vol(12), 40) and np.isclose(vol(35), -80)
