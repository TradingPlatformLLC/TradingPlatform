"""Later scans make a new prediction: shown and sent, never saved in Score History or graded."""

import asyncio
from datetime import datetime, timedelta

import pytest

from backend import forecast, learning, main, notify, storage, user_settings

ET = learning.ET
DAY = datetime(2026, 12, 15, 8, 45, tzinfo=ET)


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    monkeypatch.setattr(main, "grade_predictions", lambda fresh=False: 0)


def fc(pct, at):
    return {"direction": "up" if pct > 0 else "down", "change_pct": pct, "close": round(600 * (1 + pct / 100), 2),
            "range": [596.0, 604.0], "prob_up": 60, "made_at": at.isoformat(), "prev_close": 600.0}


def scan(monkeypatch, at, pct):
    real = learning.record_prediction
    monkeypatch.setattr(learning, "record_prediction", lambda b, t, m, forecast=None: real(b, t, m, now=at, forecast=forecast))
    monkeypatch.setattr(main, "today_et", lambda: at.date())
    tech = {"score": 10.0, "price": 600.0, "indicators": {"vix": 15.87}}
    rec = main.save_scan_results({"generated_at": at.isoformat(), "categories": []}, tech, fc(pct, at) if pct else None)
    monkeypatch.setattr(learning, "record_prediction", real)
    return rec


def shown():
    p = learning.load_preds()[-1]
    return p["forecast"], main.new_forecast({**p, "graded": bool(p["outcome"])})


def test_the_original_stays_and_each_scan_replaces_the_new_one(monkeypatch):
    scan(monkeypatch, DAY, 0.4)
    assert shown() == (fc(0.4, DAY), None)                              # one scan: just the original
    scan(monkeypatch, DAY + timedelta(hours=2), -0.3)
    scan(monkeypatch, DAY + timedelta(hours=4), -0.6)
    original, new = shown()
    assert original["change_pct"] == 0.4 and new["change_pct"] == -0.6
    assert len(learning.load_preds()) == 1 and "-0.6" not in str(storage.load("predictions"))
    scan(monkeypatch, DAY + timedelta(days=1), 0.2)                     # the next morning starts clean
    assert shown() == (fc(0.2, DAY + timedelta(days=1)), None)


def test_every_scan_before_the_close_makes_one(monkeypatch):
    made = []

    async def make(*a):
        made.append(1)
        return {"x": 1}
    monkeypatch.setattr(forecast, "make", make)
    monkeypatch.setattr(main, "technical_summary", lambda *a: "")
    monkeypatch.setattr(learning, "prediction_blocked", lambda now: None)
    assert asyncio.run(main.make_day_forecast({}, {})) and asyncio.run(main.make_day_forecast({}, {}))
    monkeypatch.setattr(learning, "prediction_blocked", lambda now: "closed")
    assert asyncio.run(main.make_day_forecast({}, {})) is None and len(made) == 2


def test_the_phone_gets_both(monkeypatch):
    dash = {"overall": {"score": 5, "label": "Neutral", "news_score": 0, "technical_score": 0},
            "saved_prediction": {"forecast": fc(0.4, DAY)}, "new_forecast": fc(-0.6, DAY + timedelta(hours=4))}
    lines = notify.compose(dash, "America/Chicago", "Updated scan", now=DAY + timedelta(hours=4))[1].splitlines()
    i = next(i for i, x in enumerate(lines) if x.startswith("Original forecast (7:45 AM): ▲ +0.40% → 602.40"))
    assert lines[i + 1].startswith("New prediction (11:45 AM): ▼ -0.60% → 596.40")


def test_every_scan_is_sent_even_with_an_older_saved_choice():
    storage.save(user_settings.KEY, {"notify_when": "first", "notify_topic": "spydesk-abc123"})
    assert user_settings.get()["notify_when"] == "every"
    user_settings.update({"notify_when": "first"})                      # chosen again: respected
    assert user_settings.get()["notify_when"] == "first"


def test_the_default_range_narrows_through_the_day():
    m = learning.default_model()
    wide, narrow = (forecast.combine(None, 0.2, 600.0, 1.0, m, left)["range"] for left in (1.0, 0.25))
    assert round((wide[1] - wide[0]) / (narrow[1] - narrow[0]), 1) == 2.0
