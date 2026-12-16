"""Actual results of calendar events: economic releases and earnings."""

import asyncio
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from backend import calendar_service, event_results, llm, storage
from backend.event_results import ET


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)


RETAIL = {"date": "2026-12-15", "time_et": "8:30 AM ET", "title": "Retail Sales m/m", "category": "economy",
          "importance": "high", "forecast": "0.3%", "previous": "0.1%", "actual": "", "source": "econ-feed"}
NVDA = {"date": "2026-12-14", "time_et": "", "title": "NVDA earnings", "category": "earnings",
        "importance": "high", "source": "yfinance"}


def test_numbers_and_comparison():
    assert event_results.number("215K") == 215000 and event_results.number("-0.2%") == -0.2
    assert event_results.compare("0.6%", "0.3%") == "above"
    assert event_results.compare("-0.1%", "0.3%") == "below"
    assert event_results.compare("0.3%", "0.3%") == "in line"
    assert event_results.compare("n/a", "0.3%") == "unknown"


def test_only_released_events_are_due():
    morning = datetime(2026, 12, 15, 8, 35, tzinfo=ET)
    assert event_results.due([RETAIL], morning) == []                       # 8:30 + 10 min not reached
    assert event_results.due([RETAIL], datetime(2026, 12, 15, 9, 0, tzinfo=ET)) == [RETAIL]
    assert event_results.due([NVDA], datetime(2026, 12, 14, 15, 0, tzinfo=ET)) == []   # reports after the close
    assert event_results.due([NVDA], datetime(2026, 12, 15, 8, 0, tzinfo=ET)) == [NVDA]


def test_the_ai_reads_the_number_from_headlines(monkeypatch):
    seen = {}

    def collect(query, days):
        seen["query"] = query
        return [{"title": "US retail sales rise 0.6% in November, beating forecasts", "source": "Reuters",
                 "published": datetime(2026, 12, 15, 13, 40, tzinfo=timezone.utc), "url": "u"},
                {"title": "Retail sales preview: economists expect 0.3%", "source": "X",
                 "published": datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc), "url": "v"}]  # before: dropped

    async def fake(system, prompt, cls):
        seen["prompt"] = prompt
        return cls(found=True, actual="+0.6%", vs_forecast="above", summary="Stronger spending; yields up.")

    monkeypatch.setattr(llm, "structured", fake)
    n = asyncio.run(event_results.fill_releases([RETAIL], datetime(2026, 12, 15, 9, 0, tzinfo=ET), collect))
    assert n == 1 and "Retail Sales m/m December 2026" == seen["query"]
    assert "Forecast: 0.3%" in seen["prompt"] and "preview" not in seen["prompt"]
    ev = event_results.attach([RETAIL])[0]
    assert ev["result"]["actual"] == "+0.6%" and ev["result"]["vs_forecast"] == "above"
    assert "actual +0.6% vs forecast 0.3% (above forecast)" in event_results.result_text(ev["result"])
    assert event_results.due([RETAIL], datetime(2026, 12, 15, 10, 0, tzinfo=ET)) == []  # found: not looked up again


def test_not_found_is_tried_again_a_few_times_then_dropped(monkeypatch):
    async def fake(system, prompt, cls):
        return cls(found=False, actual="", vs_forecast="unknown", summary="")
    monkeypatch.setattr(llm, "structured", fake)
    collect = lambda q, d: [{"title": "Retail sales due today", "published": None}]  # noqa: E731
    now = datetime(2026, 12, 15, 9, 0, tzinfo=ET)
    for _ in range(event_results.MAX_ATTEMPTS):
        assert event_results.due([RETAIL], now) == [RETAIL]
        assert asyncio.run(event_results.fill_releases([RETAIL], now, collect)) == 0
    assert event_results.due([RETAIL], now) == [] and "result" not in event_results.attach([RETAIL])[0]


def test_a_feed_actual_is_used_without_the_ai():
    ev = event_results.attach([{**RETAIL, "actual": "0.6%"}])[0]
    assert ev["result"]["actual"] == "0.6%" and ev["result"]["source"] == "Calendar feed"


def test_earnings_result_from_yahoo(monkeypatch):
    row = pd.Series({"EPS Estimate": 0.85, "Reported EPS": 0.89, "Surprise(%)": 4.7})
    monkeypatch.setattr(event_results, "_earnings_row", lambda sym, d: row)
    assert event_results.fill_earnings([NVDA], datetime(2026, 12, 15, 8, 0, tzinfo=ET)) == 1
    r = event_results.attach([NVDA])[0]["result"]
    assert (r["actual"], r["forecast"], r["vs_forecast"], r["surprise_pct"]) == ("EPS $0.89", "EPS $0.85", "above", 4.7)


def test_not_yet_reported_earnings_stay_pending(monkeypatch):
    row = pd.Series({"EPS Estimate": 0.85, "Reported EPS": float("nan"), "Surprise(%)": float("nan")})
    monkeypatch.setattr(event_results, "_earnings_row", lambda sym, d: row)
    assert event_results.fill_earnings([NVDA], datetime(2026, 12, 15, 8, 0, tzinfo=ET)) == 0
    assert "result" not in event_results.attach([NVDA])[0]


def test_calendar_keeps_past_earnings_and_feed_numbers(monkeypatch):
    today = datetime.now(ET).date()
    past = {**NVDA, "date": (today - timedelta(days=2)).isoformat()}
    storage.save("calendar", {"fetched_events": [past]})
    monkeypatch.setattr(calendar_service, "fetch_earnings", lambda: [])
    monkeypatch.setattr(calendar_service, "fetch_econ_week", lambda: calendar_service.parse_econ_feed([
        {"country": "USD", "impact": "High", "title": "Retail Sales m/m", "date": "2026-12-15T08:30:00-05:00",
         "forecast": "0.3%", "previous": "0.1%", "actual": "0.6%"}]))
    out = asyncio.run(calendar_service.refresh())
    titles = [e["title"] for e in out["fetched_events"]]
    assert "NVDA earnings" in titles
    retail = next(e for e in out["fetched_events"] if e["title"] == "Retail Sales m/m")
    assert (retail["forecast"], retail["previous"], retail["actual"]) == ("0.3%", "0.1%", "0.6%")
