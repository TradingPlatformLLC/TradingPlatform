"""Data health checks and their phone alerts."""

import asyncio
from datetime import datetime, timedelta

import pytest

from backend import health, main, notify, storage, user_settings
from backend.health import ET

OPEN = datetime(2026, 12, 15, 11, 0, tzinfo=ET)     # a Tuesday, mid-session
SAT = datetime(2026, 12, 19, 11, 0, tzinfo=ET)


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)


def good_tech(**over):
    t = {"data_source": "live", "price": 680.0, "history": [{"date": "2026-12-15"}], "frames_missing": {},
         "vol_regime": {"vix": 15.2, "vix9d": 14.0, "vix3m": 17.0, "vvix": 90},
         "straddle": {"move_pct": 0.8, "expiry": "2026-12-15", "priced_by": "mid"},
         "positioning": {"regime": "long", "strikes": [{}], "pcr_oi": 1.2, "expiries": ["2026-12-15"]},
         "breadth": {"weights": {str(i): 1 for i in range(10)}, "quotes": {str(i): {"price": 1} for i in range(10)}},
         "world": {"markets": [{"symbol": "ES=F", "time": OPEN.isoformat()}] + [{"symbol": f"X{i}"} for i in range(12)]}}
    t.update(over)
    return t


def test_a_healthy_report_passes_every_check():
    out = health.check_market(good_tech(), OPEN)
    assert all(ok for ok, _ in out.values()), out


@pytest.mark.parametrize("over, key, words", [
    ({"data_source": "demo"}, "spy_daily", "SAMPLE"),
    ({"data_source": "cache"}, "spy_daily", "download failed"),
    ({"history": [{"date": "2026-12-12"}]}, "spy_daily", "expected 2026-12-15"),
    ({"price": 0.5}, "spy_daily", "looks wrong"),
    ({"frames_missing": {"1d": "Yahoo sent no 1-minute data"}}, "spy_intraday", "1-minute"),
    ({"vol_regime": {"vix": 0.0}}, "vix", "looks wrong"),
    ({"straddle": None}, "straddle", "no at-the-money"),
    ({"straddle": {"move_pct": 0.8, "expiry": "x", "priced_by": "last"}}, "straddle", "no live bid/ask"),
    ({"positioning": None}, "positioning", "no usable"),
    ({"breadth": {"weights": {str(i): 1 for i in range(10)}, "quotes": {"0": {"price": 1}}}}, "breadth", "only 1 of 10"),
    ({"world": {"markets": []}}, "world", "only 0 of 13"),
])
def test_each_kind_of_failure_is_caught(over, key, words):
    ok, detail = health.check_market(good_tech(**over), OPEN)[key]
    assert ok is False and words in detail


def test_session_only_checks_wait_for_the_session():
    out = health.check_market(good_tech(frames_missing={"1d": "x"}, straddle=None, history=[{"date": "2026-12-18"}]), SAT)
    assert out["spy_intraday"][0] is None and out["straddle"][0] is None and out["spy_daily"][0] is True


def test_calendar_and_news_checks():
    cov = {"econ_ok": True, "earnings_ok": True, "problems": []}
    up = [{"source": "yfinance", "date": "2099-01-01"}] * 30
    econ = [{"source": "econ-feed", "date": "2026-12-16"}]
    out = health.check_calendar(cov, up + econ, None, OPEN)
    assert out["econ_calendar"][0] and out["earnings"][0]
    out = health.check_calendar(cov, up, None, OPEN)
    assert out["econ_calendar"][0] is False and "zero releases" in out["econ_calendar"][1]
    assert health.check_calendar(cov, up[:5] + econ, None, OPEN)["earnings"][0] is False
    assert "Yahoo down" in health.check_calendar(cov, up + econ, "Yahoo down", OPEN)["earnings"][1]
    assert health.check_news({})["news"][0] is None
    assert health.check_news({"google": {"calls": 10, "failures": 6, "items": 3}})["news"][0] is False
    assert "format change" in health.check_news({"google": {"calls": 10, "failures": 0, "items": 0}})["news"][1]
    assert health.check_news({"google": {"calls": 10, "failures": 1, "items": 80}})["news"][0] is True


def test_a_problem_is_confirmed_on_the_second_failure_alerted_once_and_fixed():
    bad = {"world": (False, "only 2 of 13 markets came back")}
    assert health.record(bad, OPEN) == {"new": [], "fixed": [], "remind": []}
    assert health.load()["checks"]["world"]["status"] == "watching"
    assert health.record(bad, OPEN + timedelta(minutes=15))["new"] == ["world"]
    assert health.record(bad, OPEN + timedelta(minutes=30))["new"] == []            # not again
    assert health.summary()["problems"] == 1
    assert health.record(bad, OPEN + timedelta(hours=25))["remind"] == ["world"]     # a day later: reminded
    assert health.record({"world": (True, "13 of 13")}, OPEN + timedelta(hours=26))["fixed"] == ["world"]
    assert health.summary()["problems"] == 0
    assert [l["event"] for l in health.load()["log"]] == ["problem", "fixed"]


def test_a_single_blip_is_forgotten():
    health.record({"vix": (False, "no VIX reading")}, OPEN)
    out = health.record({"vix": (True, "VIX 15")}, OPEN + timedelta(minutes=15))
    assert out == {"new": [], "fixed": [], "remind": []} and health.load()["log"] == []


def test_a_skipped_check_keeps_an_open_problem_open():
    bad = {"spy_intraday": (False, "no bars")}
    health.record(bad, OPEN)
    health.record(bad, OPEN + timedelta(minutes=15))
    health.record({"spy_intraday": (None, "checked during the session")}, SAT)
    assert health.load()["checks"]["spy_intraday"]["status"] == "problem"


def test_messages_and_report():
    bad = {"world": (False, "only 2 of 13 markets came back")}
    health.record(bad, OPEN)
    changes = health.record(bad, OPEN + timedelta(minutes=15))
    title, text, tags, prio = health.message(changes)
    assert title == "Data problem: Futures & world markets" and "only 2 of 13" in text and prio == 4
    assert "PROBLEM: Futures & world markets" in health.details()["report"]
    fixed = health.record({"world": (True, "ok")}, OPEN + timedelta(hours=1))
    assert health.message(fixed)[0] == "Data fixed: Futures & world markets"
    assert health.message({"new": [], "fixed": [], "remind": []}) is None


def test_the_app_sends_the_alert_to_the_phone(monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send", lambda topic, title, text, tags="", priority=3: sent.append((topic, title)))
    user_settings.update({"notify_topic": "spydesk-test-topic1"})
    bad = good_tech(world={"markets": []})
    asyncio.run(main.run_health_checks(bad, now=OPEN))
    asyncio.run(main.run_health_checks(bad, now=OPEN + timedelta(minutes=15)))
    # (the empty test calendar is a problem too: one message lists them all)
    assert len(sent) == 1 and sent[0][0] == "spydesk-test-topic1" and sent[0][1].endswith("data problems: Futures & world markets")
    user_settings.update({"notify_data_problems": False})
    asyncio.run(main.run_health_checks(good_tech(), now=OPEN + timedelta(minutes=30)))
    assert len(sent) == 1                                   # alerts off: the fix isn't sent either
