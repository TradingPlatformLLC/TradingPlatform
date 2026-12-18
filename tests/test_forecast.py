"""The day's close forecast: made by the first full scan, graded at the close, blend learned."""

import asyncio
from datetime import datetime

import pandas as pd
import pytest

from backend import forecast, learning, llm, storage
from backend.learning import ET


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)


TECH = {"price": 603.0, "change_pct": 0.5, "score": 30.0, "indicators": {"vix": 15.87}, "components": [],
        "frames": {"1d": {"score": 40.0}, "5d": {"score": -10.0}}}  # prev close 600, ~1% expected move
BRIEF = {"summary": "Calm.", "categories": [{"key": "earnings", "name": "Earnings", "score": 40, "confidence": 0.8,
                                             "headline": "Beat", "rationale": "Strong"}]}


def ai_reply(**kw):
    base = dict(direction="up", change_pct=0.6, close_low=601.0, close_high=608.0, prob_up=64, confidence="medium",
                drivers=["Earnings beat", "1 Day chart strong"], risks=["CPI tomorrow"], reasoning="Up day.")
    base.update(kw)
    return forecast.DayForecast(**base)


def test_the_ai_sees_every_area_and_the_forecast_is_blended(monkeypatch):
    seen = {}

    async def fake(system, prompt, cls):
        seen["prompt"] = prompt
        return ai_reply()
    monkeypatch.setattr(llm, "structured", fake)
    model = learning.default_model()
    fc = asyncio.run(forecast.make(BRIEF, TECH, "1 Day chart ... VOLATILITY REGIME ... straddle", [
        {"time_et": "8:30 AM ET", "title": "CPI m/m", "importance": "high", "forecast": "0.2%"}], model, [],
        datetime(2026, 12, 15, 8, 45, tzinfo=ET)))
    p = seen["prompt"]
    for part in ("Yesterday's close: 600.0", "Earnings: +40", "Strong", "VOLATILITY REGIME", "CPI m/m", "Learned day score",
                 "Track record"):
        assert part in p, part
    assert fc["ai_pct"] == 0.6 and fc["prev_close"] == 600.0
    expect = round(0.6 * 0.6 + 0.4 * fc["formula_pct"], 2)
    assert fc["change_pct"] == expect and fc["close"] == round(600 * (1 + expect / 100), 2)
    assert fc["range"] == [601.0, 608.0] and fc["prob_up"] == 64 and fc["drivers"][0] == "Earnings beat"
    assert fc["direction"] == ("up" if expect >= 0.5 else "flat")


def test_without_the_ai_the_formula_forecast_is_used(monkeypatch):
    async def broken(system, prompt, cls):
        raise RuntimeError("no model")
    monkeypatch.setattr(llm, "structured", broken)
    fc = asyncio.run(forecast.make(BRIEF, TECH, "", [], learning.default_model(), [], datetime(2026, 12, 15, 8, 45, tzinfo=ET)))
    assert fc["ai_pct"] is None and fc["change_pct"] == fc["formula_pct"] and not fc["ai_ok"]
    assert fc["range"][0] < fc["close"] < fc["range"][1]


def test_a_wild_ai_answer_is_kept_in_bounds():
    out = forecast.combine({"change_pct": 9.0, "close_low": 1.0, "close_high": 2.0, "prob_up": 90, "confidence": "high",
                            "drivers": [], "risks": [], "reasoning": "", "direction": "up"}, 0.2, 600.0, 1.0,
                           learning.default_model())
    assert out["change_pct"] <= 3.0 and out["range"][0] < out["close"] < out["range"][1]


def fc_record(pct, ai=0.6, formula=0.2):
    return {"change_pct": pct, "close": round(600 * (1 + pct / 100), 2), "range": [598.0, 606.0],
            "direction": forecast.direction_of(pct, 1.0), "prev_close": 600.0, "em_pct": 1.0,
            "ai_pct": ai, "formula_pct": formula, "blend_ai": 0.6}


def test_grading_against_the_close():
    r = forecast.grade(fc_record(0.6), 604.2)
    assert r["actual_pct"] == 0.7 and r["direction_hit"] and r["in_range"] and r["miss_pct"] == -0.1
    r = forecast.grade(fc_record(0.6), 597.0)
    assert not r["direction_hit"] and not r["in_range"]
    flat = fc_record(0.2)
    assert forecast.grade(flat, 601.0)["direction_hit"]       # flat call, SPY +0.17%: right
    assert not forecast.grade(flat, 606.0)["direction_hit"]   # flat call, SPY +1%: wrong


def test_the_blend_moves_toward_the_closer_forecast():
    model = learning.default_model()
    fc = fc_record(0.44, ai=0.6, formula=0.2)
    fc["result"] = forecast.grade(fc, 603.6)   # +0.6%: the AI was spot on
    change = forecast.learn(fc, model)
    assert model["forecast_blend"]["ai"] > forecast.BLEND_START and "AI" in change["text"]
    fc2 = fc_record(0.44, ai=0.6, formula=-0.5)
    fc2["result"] = forecast.grade(fc2, 597.0)  # -0.5%: the formula was right
    forecast.learn(fc2, model)
    forecast.learn(fc2, model)
    assert model["forecast_blend"]["ai"] < forecast.BLEND_START + forecast.BLEND_RATE


def test_saved_with_the_prediction_and_graded_at_the_close():
    learning.record_prediction({"categories": [{"key": "earnings", "score": 40, "confidence": 0.8}]},
                               {"score": 0.0, "price": 600.0, "indicators": {"vix": 15.87}}, learning.load_model(),
                               now=datetime(2026, 12, 15, 8, 45, tzinfo=ET), forecast=fc_record(0.6))
    assert not learning.needs_forecast(datetime(2026, 12, 15, 9, 30, tzinfo=ET))   # today already has one
    assert learning.needs_forecast(datetime(2026, 12, 16, 8, 45, tzinfo=ET))
    assert not learning.needs_forecast(datetime(2026, 12, 15, 17, 0, tzinfo=ET))   # after the close
    spy = pd.DataFrame({"Open": [600, 601], "High": [600, 605], "Low": [600, 600], "Close": [600.0, 604.2],
                        "Volume": [1, 1]}, index=pd.to_datetime(["2026-12-14", "2026-12-15"]))
    learning.update(spy, data_is_real=True, now=datetime(2026, 12, 15, 16, 20, tzinfo=ET))
    p = storage.load("predictions")[0]
    assert p["forecast"]["result"]["direction_hit"] and p["forecast"]["result"]["close"] == 604.2
    assert learning.load_model()["forecast_blend"]["ai"] != forecast.BLEND_START
    st = learning.stats(storage.load("predictions"))["forecast"]
    assert st["count"] == 1 and st["hit_rate"] == 100.0


def test_ask_ai_sees_the_forecast_and_its_result():
    from backend import chat

    p = {"target_date": "2026-12-15", "scanned_at": "2026-12-15T08:45:00-05:00", "overall": 30, "label": "Bullish",
         "news_score": 40, "tech_score": 20, "categories": [], "forecast": {**fc_record(0.6), "made_at": "2026-12-15T08:45:00-05:00",
                                                                           "prob_up": 64, "confidence": "medium", "day_score": 30}}
    p["forecast"]["result"] = forecast.grade(p["forecast"], 604.2)
    text = "\n".join(chat._prediction_detail(p, {}))
    assert "CLOSE FORECAST" in text and "+0.60%" in text and "direction RIGHT" in text


def test_formula_adds_the_score_to_the_move_already_made():
    from datetime import datetime
    from backend import forecast

    assert forecast.formula_pct(0, 1.0, known_pct=1.0) == 1.0      # neutral score: stays where it is
    assert forecast.formula_pct(40, 1.0) == 1.0                     # before any move: one expected move
    assert forecast.formula_pct(40, 1.0, known_pct=1.0, session_left=0.25) == round((1.01 * 1.005 - 1) * 100, 2)
    ET = forecast.ET
    assert forecast.session_left(datetime(2026, 12, 15, 8, 0, tzinfo=ET)) == 1.0
    assert forecast.session_left(datetime(2026, 12, 15, 12, 45, tzinfo=ET)) == 0.5
    assert forecast.session_left(datetime(2026, 12, 24, 11, 15, tzinfo=ET)) == 0.5   # half day: 1 PM close
