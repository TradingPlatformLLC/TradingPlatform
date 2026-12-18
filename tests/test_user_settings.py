"""Gear-menu settings: saved, validated, and the scheduled scan time follows the chosen time zone."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from backend import main, storage, user_settings
from backend.user_settings import ET


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)


def test_defaults_are_central_and_saved_values_stick():
    assert user_settings.get()["timezone"] == "America/Chicago"
    user_settings.update({"timezone": "America/Los_Angeles", "clock": "24h", "quick_update_minutes": 30})
    v = user_settings.get()
    assert (v["timezone"], v["clock"], v["quick_update_minutes"]) == ("America/Los_Angeles", "24h", 30)


def test_scan_time_is_typed_in_local_time_and_kept_in_market_time():
    user_settings.update({"timezone": "America/Chicago"})
    out = user_settings.update({"auto_scan_time_local": "07:45"})
    assert user_settings.get()["auto_scan_time_et"] == "08:45"   # 7:45 Central = 8:45 Eastern
    assert out["auto_scan_time_local"] == "07:45"
    # switching the display zone shows the same moment in the new zone
    out = user_settings.update({"timezone": "America/Los_Angeles"})
    assert out["auto_scan_time_local"] == "05:45"


@pytest.mark.parametrize("bad", [{"timezone": "Mars/Base"}, {"clock": "13h"}, {"quick_update_minutes": 7},
                                 {"auto_scan_time_local": "25:00"}, {"auto_scan_time_local": "8am"}])
def test_bad_values_are_refused(bad):
    with pytest.raises(ValueError):
        user_settings.update(bad)


def test_settings_api_round_trip():
    c = TestClient(main.app)
    assert c.put("/api/settings", json={"timezone": "America/Denver"}).status_code == 200
    body = c.get("/api/settings").json()
    assert body["timezone"] == "America/Denver" and "America/Chicago" in body["timezones"]
    assert c.put("/api/settings", json={"clock": "nope"}).status_code == 400


def test_auto_scan_follows_settings():
    cfg = {**user_settings.get(), "auto_scan_enabled": True, "auto_scan_time_et": "08:45"}
    wed_847 = datetime(2026, 12, 16, 8, 47, tzinfo=ET)
    assert main.auto_scan_due(wed_847, cfg, None)
    assert not main.auto_scan_due(datetime(2026, 12, 16, 8, 40, tzinfo=ET), cfg, None)
    assert not main.auto_scan_due(wed_847, cfg, wed_847)                             # already ran today
    assert not main.auto_scan_due(wed_847, {**cfg, "auto_scan_enabled": False}, None)
    assert not main.auto_scan_due(datetime(2026, 12, 19, 9, 0, tzinfo=ET), cfg, None)  # Saturday


def test_chart_settings_merge_and_validate():
    c = user_settings.get()["chart"]
    assert c["type"] == "candles" and c["support_resistance"] and not c["bbands"]
    out = user_settings.update({"chart": {"bbands": True, "type": "line"}})
    assert out["chart"]["bbands"] is True and out["chart"]["type"] == "line" and out["chart"]["sma20"] is True
    with pytest.raises(ValueError):
        user_settings.update({"chart": {"rsi_on_moon": True}})
    with pytest.raises(ValueError):
        user_settings.update({"chart": {"type": "renko"}})


def test_trade_style_defaults_to_1_2_dte_and_is_validated():
    assert user_settings.get()["trade_style"] == "1-2dte"
    assert set(user_settings.public()["trade_styles"]) == {"0dte", "1-2dte", "weekly"}
    user_settings.update({"trade_style": "weekly"})
    assert user_settings.get()["trade_style"] == "weekly"
    with pytest.raises(ValueError):
        user_settings.update({"trade_style": "monthly"})


def test_delete_api_removes_the_day_from_the_history():
    from backend import learning
    from backend.categories import CATEGORIES

    cats = [{"key": c.key, "score": 10, "confidence": 0.5, "headline": ""} for c in CATEGORIES]
    learning.record_prediction({"categories": cats}, {"score": 0.0, "price": 600.0, "indicators": {}},
                               learning.load_model(), now=datetime(2026, 12, 16, 8, 45, tzinfo=ET))
    client = TestClient(main.app)
    r = client.delete("/api/history/2026-12-16")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert client.delete("/api/history/2026-12-16").status_code == 404
    assert learning.load_preds() == []


def test_final_grade_time_choices_and_validation():
    pub = user_settings.public()
    assert pub["grade_after_close_minutes"] == 15
    first = pub["grade_choices"][0]
    assert first == {"minutes": 15, "et": "16:15", "local": "15:15"}       # shown in Central time
    user_settings.update({"grade_after_close_minutes": 90})
    assert user_settings.get()["grade_after_close_minutes"] == 90
    with pytest.raises(ValueError):
        user_settings.update({"grade_after_close_minutes": 5})              # before the official close settles


def test_final_grade_runs_once_a_trading_day_at_the_chosen_time():
    wed = datetime(2026, 12, 16, 16, 14, tzinfo=ET)
    assert not main.final_grade_due(wed, None)
    assert main.final_grade_due(wed.replace(minute=15), None)
    assert not main.final_grade_due(wed.replace(minute=20), wed.date())     # already ran today
    assert not main.final_grade_due(datetime(2026, 12, 19, 17, 0, tzinfo=ET), None)   # Saturday


def test_final_grade_checks_and_scores_late_news_before_grading(monkeypatch):
    import asyncio

    from backend import learning, news_agent

    order = []
    monkeypatch.setattr(main, "latest_brief", lambda: {"generated_at": "2026-12-15T08:45:00-05:00"})
    monkeypatch.setattr(main.news_watch, "check", lambda brief: order.append("check") or {"categories": {}})
    monkeypatch.setattr(learning, "log_later_news", lambda watch: order.append("log") or 0)
    monkeypatch.setattr(learning, "surprise_due", lambda: [{"target_date": "2026-12-15"}])

    async def fake_score(rec):
        order.append("score")
        return {"status": "scored", "score": -80}

    monkeypatch.setattr(news_agent, "score_late_news", fake_score)
    monkeypatch.setattr(learning, "save_surprise", lambda d, s: order.append(("save", d, s["score"])))
    monkeypatch.setattr(main, "grade_predictions", lambda fresh=False: order.append("grade") or 1)
    assert asyncio.run(main.run_final_grade()) == 1
    assert order == ["check", "log", "score", ("save", "2026-12-15", -80), "grade"]


def test_scheduled_scan_repeats_until_the_close():
    cfg = {**user_settings.get(), "auto_scan_enabled": True, "auto_scan_time_et": "08:45", "auto_scan_repeat_minutes": 60}
    first = datetime(2026, 12, 16, 8, 45, tzinfo=ET)
    assert not main.auto_scan_due(datetime(2026, 12, 16, 9, 30, tzinfo=ET), cfg, first)
    assert main.auto_scan_due(datetime(2026, 12, 16, 9, 45, tzinfo=ET), cfg, first)
    assert not main.auto_scan_due(datetime(2026, 12, 16, 16, 5, tzinfo=ET), cfg, first)     # after the close
    assert not main.auto_scan_due(datetime(2026, 12, 24, 13, 10, tzinfo=ET), cfg,           # half day: 1 PM close
                                  datetime(2026, 12, 24, 11, 0, tzinfo=ET))
    assert main.auto_scan_due(datetime(2026, 12, 17, 8, 50, tzinfo=ET), cfg, first)        # next day's first
    once = {**cfg, "auto_scan_repeat_minutes": 0}
    assert not main.auto_scan_due(datetime(2026, 12, 16, 14, 0, tzinfo=ET), once, first)


def test_next_scheduled_scan():
    cfg = {**user_settings.get(), "auto_scan_enabled": True, "auto_scan_time_et": "08:45", "auto_scan_repeat_minutes": 120}
    wed = lambda h, m: datetime(2026, 12, 16, h, m, tzinfo=ET)  # noqa: E731
    assert main.next_auto_scan(wed(7, 0), cfg, None) == wed(8, 45)
    assert main.next_auto_scan(wed(9, 0), cfg, wed(8, 45)) == wed(10, 45)
    assert main.next_auto_scan(wed(15, 0), cfg, wed(14, 45)) == datetime(2026, 12, 17, 8, 45, tzinfo=ET)  # 16:45 is after the close
    assert main.next_auto_scan(datetime(2026, 12, 18, 17, 0, tzinfo=ET), cfg, None) == \
        datetime(2026, 12, 21, 8, 45, tzinfo=ET)                                                         # Friday evening -> Monday
    assert main.next_auto_scan(wed(9, 0), {**cfg, "auto_scan_enabled": False}, None) is None


def test_repeat_setting_is_validated():
    assert user_settings.update({"auto_scan_repeat_minutes": 90})["auto_scan_repeat_minutes"] == 90
    with pytest.raises(ValueError):
        user_settings.update({"auto_scan_repeat_minutes": 7})
