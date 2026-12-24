"""Futures prices that stop early (seen at midnight, Dec 24 2026): asked for again, and never passed off as current."""

import sys
import types
from datetime import datetime, timedelta

import pandas as pd
import pytest

from backend import breadth, health, storage, world

ET = world.ET


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    world._cache.clear()


def quotes(monkeypatch, hours_old):
    t = (datetime.now(ET) - timedelta(hours=hours_old)).isoformat()
    monkeypatch.setattr(breadth, "_changes", lambda s: {
        "ES=F": {"price": 6800.0, "prev_close": 6800.0, "change_pct": 0.0, "time": t},
        "^N225": {"price": 50000.0, "prev_close": 50000.0, "change_pct": 0.0, "time": t}})


def yahoo(monkeypatch, bar_at, meta):
    bars = pd.DataFrame({"Close": [6810.0]}, index=pd.DatetimeIndex([bar_at]))
    asked = []

    def ticker(s):
        asked.append(s)
        return types.SimpleNamespace(history=lambda **k: bars, history_metadata=meta)
    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=ticker))
    return asked


def test_an_old_price_is_replaced_by_the_newest_one(monkeypatch):
    now = datetime.now(ET)
    quotes(monkeypatch, 7)
    asked = yahoo(monkeypatch, now - timedelta(hours=3),
                  {"regularMarketPrice": 6868.0, "regularMarketTime": int((now - timedelta(minutes=10)).timestamp())})
    es, nikkei = world.fetch(force=True)["markets"]
    assert asked == ["ES=F"]                                    # Tokyo is simply closed: not asked again
    assert es["price"] == 6868.0 and es["change_pct"] == pytest.approx(1.0) and not es["stale"]
    assert not nikkei["stale"]


def test_a_recent_price_isnt_asked_for_twice(monkeypatch):
    quotes(monkeypatch, 0.2)
    asked = yahoo(monkeypatch, datetime.now(ET), {})
    world.fetch(force=True)
    assert asked == []


@pytest.mark.parametrize("fails", [True, False])
def test_still_old_is_said_and_kept_off_the_phone(monkeypatch, fails):
    quotes(monkeypatch, 7)
    yahoo(monkeypatch, datetime.now(ET) - timedelta(hours=9), {})
    if fails:
        monkeypatch.setattr(world, "_latest", lambda s: 1 / 0)
    data = world.fetch(force=True)
    assert data["markets"][0]["price"] == 6800.0 and data["markets"][0]["stale"]
    assert "OLD: last trade" in world.summary_lines(data)[1]
    assert world.futures_line(data) is None


def test_the_alert_is_readable():
    now = datetime(2026, 12, 24, 6, 2, tzinfo=ET)
    rows = [{"symbol": "ES=F", "time": "2026-12-23T23:58:00-05:00"}] + [{"symbol": str(i)} for i in range(12)]
    ok, text = health.check_market({"world": {"markets": rows}}, now)["world"]
    assert ok is False and text == "S&P futures price is old: Yahoo's latest is from Wed Dec 23, 11:58 PM ET"
