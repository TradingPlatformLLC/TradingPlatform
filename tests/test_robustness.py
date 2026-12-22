"""Things that go wrong in real life: Yahoo down, damaged files, a crashed model, other websites."""

import asyncio
import time
from datetime import date, datetime

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend import (calendar_service, day_review, forecast, health, learning, llm, main, market_data as md,
                     news_agent, notify, storage, user_settings)
from backend.market_calendar import computed_events

ET = learning.ET


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    md._CACHE.clear()
    yield
    md._CACHE.clear()
    main.grade_state["error"] = None


def bars(*days):
    idx = pd.to_datetime([d for d, _ in days])
    c = [x for _, x in days]
    return pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Volume": 1}, index=idx)


# ---------------------------------------------------------------- saved files

def test_a_damaged_history_is_restored_from_the_backup():
    storage.save("predictions", [{"day": 1}])
    storage.save("predictions", [{"day": 1}, {"day": 2}])      # the first change today backs up the file before it
    (storage.DATA_DIR / "predictions.json").write_text('[{"day": 1}, {"da')
    assert storage.load("predictions", []) == [{"day": 1}]
    assert (storage.DATA_DIR / "predictions.json.damaged").exists()
    assert storage.load("predictions", []) == [{"day": 1}]


def test_a_file_windows_has_locked_is_tried_again(monkeypatch):
    real, tries = storage.os.replace, []

    def busy(a, b):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError("in use")
        real(a, b)
    monkeypatch.setattr(storage.os, "replace", busy)
    storage.save("x", {"a": 1})
    assert storage.load("x") == {"a": 1} and len(tries) == 3


def test_a_failed_save_keeps_the_old_file_and_no_leftovers():
    storage.save("x", {"a": 1})
    with pytest.raises(TypeError):
        storage.save("x", {("bad", "key"): 1})
    assert storage.load("x") == {"a": 1} and not list(storage.DATA_DIR.glob("*.tmp"))


# ---------------------------------------------------------------- prices

def test_grading_never_uses_a_price_from_before_the_official_close(monkeypatch):
    df = bars(("2026-12-18", 680.0), ("2026-12-21", 684.0))
    monkeypatch.setattr(md, "get_daily", lambda s, force=False: (df, "cache"))
    md._CACHE["SPY"] = (datetime(2026, 12, 21, 15, 50, tzinfo=ET).timestamp(), df, None, None)
    assert md.settled_daily("SPY")[0].index[-1].date() == date(2026, 12, 18)
    md._CACHE["SPY"] = (datetime(2026, 12, 21, 16, 16, tzinfo=ET).timestamp(), df, None, None)
    assert md.settled_daily("SPY")[0].index[-1].date() == date(2026, 12, 21)
    half = bars(("2026-12-23", 680.0), ("2026-12-24", 684.0))  # a half day settles at 1:15 PM
    monkeypatch.setattr(md, "get_daily", lambda s, force=False: (half, "cache"))
    md._CACHE["SPY"] = (datetime(2026, 12, 24, 13, 20, tzinfo=ET).timestamp(), half, None, None)
    assert md.settled_daily("SPY")[0].index[-1].date() == date(2026, 12, 24)


def test_no_prediction_from_sample_or_old_prices(monkeypatch):
    monkeypatch.setattr(main, "grade_predictions", lambda fresh=False: 0)
    monkeypatch.setattr(learning, "record_prediction", lambda *a, **k: {"saved": True})
    brief = {"generated_at": "2026-12-21T08:45:00-05:00", "categories": []}
    out = main.save_scan_results(brief, {"data_source": "demo"})
    assert out["saved"] is False and "sample" in out["reason"]
    md._CACHE["SPY"] = (time.time() - 3 * 3600, bars(("2026-12-18", 680.0)), None, None)
    assert main.save_scan_results(brief, {"data_source": "cache"})["saved"] is False
    md._CACHE["SPY"] = (time.time() - 60, bars(("2026-12-18", 680.0)), None, None)
    assert main.save_scan_results(brief, {"data_source": "cache"})["saved"] is True
    assert asyncio.run(main.make_day_forecast(brief, {"data_source": "demo"})) is None


def test_a_missing_vix_is_left_out_not_made_up(monkeypatch):
    spy = md.demo_series("SPY")
    monkeypatch.setattr(main, "get_daily_now", lambda s, f=False: (spy, "live", None))
    monkeypatch.setattr(main, "get_daily", lambda s, f=False: (md.demo_series(s), "demo"))
    monkeypatch.setattr(main, "frame_technicals", lambda *a: None)
    monkeypatch.setattr(main.volatility, "vix_family", lambda *a: {})
    monkeypatch.setattr(main.volatility, "expected_move", lambda *a, **k: None)
    t = main.spy_technicals()
    assert t["indicators"]["vix"] is None and t["vol_regime"] is None
    assert next(c for c in t["components"] if c["key"] == "volatility")["weight"] == 0


def test_no_phone_message_with_sample_prices(monkeypatch):
    user_settings.update({"notify_topic": "spydesk-test-topic1", "notify_when": "every"})
    monkeypatch.setattr(learning, "prediction_blocked", lambda now: None)
    monkeypatch.setattr(main, "build_dashboard", lambda: {"technicals": {"data_source": "demo"},
                                                          "overall": {"score": 1, "label": "Neutral"}})
    sent = []
    monkeypatch.setattr(notify, "send", lambda *a, **k: sent.append(a))
    assert asyncio.run(main.notify_after_scan({})) is False and not sent
    assert main.notify_state["error"] is None


def test_the_forecast_starts_from_yesterdays_close_even_without_a_premarket_price():
    # 8 AM and no pre-market bars: the price is yesterday's close, and change_pct is yesterday's move
    tech = {"price": 690.0, "change_pct": 1.5, "prev_close": 690.0}
    assert forecast.prev_close(tech) == 690.0 and forecast.move_so_far(tech) == 0.0
    assert forecast.move_so_far({"price": 693.45, "change_pct": 0.5, "prev_close": 690.0}) == 0.5
    assert forecast.prev_close({"price": 101.0, "change_pct": 1.0}) == 100.0  # scans saved before


# ---------------------------------------------------------------- the background loops

def test_a_loop_survives_an_error():
    async def broken():
        raise PermissionError("file in use")
    asyncio.run(main.keep_going("the final grade", broken))


def test_a_grading_error_is_reported_not_hidden(monkeypatch):
    monkeypatch.setattr(main, "settled_daily", lambda *a: (bars(("2026-12-18", 1.0)), "live"))

    def bad(*a, **k):
        raise KeyError("Close")
    monkeypatch.setattr(learning, "update", bad)
    assert main.grade_predictions() == 0
    ok, detail = health.check_scan(None, main.grade_state)["grading"]
    assert ok is False and "KeyError" in detail


def test_background_tasks_are_held_until_done():
    async def go():
        t = main.background(asyncio.sleep(0.01))
        assert t in main._background
        await t
        await asyncio.sleep(0)
        assert t not in main._background
    asyncio.run(go())


# ---------------------------------------------------------------- the AI

def _cat(headline="x", score=10):
    return {"key": "k", "name": "K", "headline": headline, "score": score, "rationale": "Ollama is gone"}


def test_a_scan_stops_when_the_ai_failed_on_most_categories():
    news_agent._check_scored([_cat("Scoring failed", 0), _cat(), _cat(), _cat()])
    with pytest.raises(RuntimeError, match="2 of 3"):
        news_agent._check_scored([_cat("Scoring failed", 0), _cat("Scoring failed", 0), _cat(),
                                  {**_cat(), "quiet": True}])


def test_the_scores_survive_a_failed_summary():
    s = news_agent._plain_summary([_cat("Tariffs", -40), _cat("Calm", 5), {**_cat(), "quiet": True}])
    assert s.key_takeaways[0] == "K -40: Tariffs" and len(s.key_takeaways) == 2


def test_thinking_is_tried_again_on_another_model(monkeypatch):
    monkeypatch.setattr(llm, "_think_supported", False)
    monkeypatch.setattr(llm, "_no_think_model", "plain:7b")
    monkeypatch.setattr(llm, "model_name", lambda: "plain:7b")
    assert llm._think_value() is None
    monkeypatch.setattr(llm, "model_name", lambda: "qwen3:14b")
    assert llm._think_value() is not None


# ---------------------------------------------------------------- calendar and health

def test_fed_dates_and_july_3():
    evs = computed_events(date(2027, 1, 1), date(2027, 12, 31))
    fed = [e["date"] for e in evs if e["category"] == "fed"]
    assert fed[0] == "2027-01-27" and "2027-11-17" in fed and "2027-10-27" not in fed and len(fed) == 7
    assert any("Independence" in e["title"] and "Early" in e["title"]
               for e in computed_events(date(2028, 7, 1), date(2028, 7, 5)))


def test_an_empty_economic_feed_is_a_failure_not_a_quiet_week(monkeypatch):
    import io

    monkeypatch.setattr(calendar_service.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"[]"))
    with pytest.raises(RuntimeError, match="no US releases"):
        calendar_service.fetch_econ_week()
    old = [{"source": "econ-feed", "date": "2026-12-01"}]     # last weeks' events don't hide it either
    now = datetime(2026, 12, 21, 10, 0, tzinfo=ET)
    assert health.check_calendar({"econ_ok": True, "earnings_ok": True}, old, None, now)["econ_calendar"][0] is False


def test_an_alert_that_couldnt_be_sent_is_tried_again(monkeypatch):
    user_settings.update({"notify_topic": "spydesk-test-topic1"})
    now = datetime(2026, 12, 21, 10, 0, tzinfo=ET)
    health.record({"vix": (False, "no VIX")}, now)
    first = health.record({"vix": (False, "no VIX")}, now)
    assert first["new"] == ["vix"]

    def down(*a, **k):
        raise OSError("no internet")
    monkeypatch.setattr(notify, "send", down)
    assert asyncio.run(main.alert_health(first)) is False
    assert health.record({"vix": (False, "no VIX")}, now)["new"] == ["vix"]
    assert len(health.load()["log"]) == 1


# ---------------------------------------------------------------- the final grade's text

def test_the_reason_never_contradicts_the_verdict():
    f = {"actual_pct": 0.05, "guess_dir": "up", "score": 30, "actual_dir": "flat", "right": [("News", 40)], "wrong": [],
         "surprise": None, "known_pct": 0, "checkpoints": []}
    assert "backed by" in day_review.rule_text(f, True) and "wrong" not in day_review.rule_text(f, True)
    assert "wrong side" in day_review.rule_text({**f, "actual_pct": -0.05}, False)
    assert "flat day, but SPY rose 0.90%" in day_review.rule_text(
        {**f, "guess_dir": "flat", "actual_dir": "up", "actual_pct": 0.9}, False)


# ---------------------------------------------------------------- other websites

def test_other_websites_cant_change_anything(monkeypatch):
    monkeypatch.setattr(learning, "reset", lambda: {"ok": True})
    c = TestClient(main.app)   # (without "with": the background loops don't start)
    assert c.post("/api/learning/reset", headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.post("/api/learning/reset", headers={"Origin": "null"}).status_code == 403
    assert c.post("/api/learning/reset", headers={"Origin": "http://testserver"}).status_code == 200
    assert c.post("/api/learning/reset").status_code == 200
