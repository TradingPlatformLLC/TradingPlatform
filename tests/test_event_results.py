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


@pytest.mark.parametrize("raw, headlines, expect", [
    ("}2.3", ["Philly Fed index plunges to -2.3 in December, far below forecasts"], "-2.3"),   # garbled minus
    ("2.3", ["Philly Fed manufacturing index falls to minus 2.3"], "-2.3"),                    # dropped minus
    ("−2.3", ["Philly Fed index drops to -2.3"], "-2.3"),                                      # unicode minus
    ("+0.6%", ["US retail sales rise 0.6% in November"], "+0.6%"),
    ("227k", ["Jobless claims fall to 227,000"], "227K"),
    ("2.3%", ["Economists saw prices up 2.1-2.3% in the range"], "2.3%"),   # a hyphen in a range isn't a sign
    ("4.5", ["Philly Fed index rises to 2.3"], None),                        # not in the headlines: not saved
    ("}2.3", ["Index at 2.3 after -2.3 last month"], None),                  # ambiguous and unreadable: no guess
    ("found it", ["Index at 2.3"], None),
])
def test_the_ais_number_must_be_in_the_headlines(raw, headlines, expect):
    assert event_results.clean_actual(raw, headlines) == expect


def test_a_garbled_saved_result_is_hidden_and_looked_up_again():
    philly = {**RETAIL, "title": "Philly Fed Manufacturing Index", "forecast": "12.3", "previous": "6.3"}
    key = event_results.event_key(philly)
    storage.save("event_results", {key: {"status": "final", "actual": "}2.3", "forecast": "12.3",
                                         "vs_forecast": "below", "source": "News headlines (read by the AI)"}})
    assert "result" not in event_results.attach([philly])[0]
    assert event_results.due([philly], datetime(2026, 12, 15, 10, 0, tzinfo=ET)) == [philly]


PHILLY = {**RETAIL, "date": "2026-12-17", "title": "Philly Fed Manufacturing Index", "forecast": "12.3", "previous": "6.3"}
PHILLY_NEWS = [{"title": t, "source": "Wire", "published": datetime(2026, 12, 17, 13, 40, tzinfo=timezone.utc), "url": "u"}
               for t in ("Philly Fed Index Unexpectedly Decreases In December",
                         "US jobless claims fall to 181,000 again as Philly Fed index slips to 2.3")]


def test_a_garbled_number_is_asked_for_again(monkeypatch):
    answers = [dict(found=True, actual="}", vs_forecast="below", summary="Factory activity slowed."),
               dict(found=True, actual="2.3", vs_forecast="below", summary="", quote="")]
    prompts = []

    async def fake(system, prompt, cls):
        prompts.append(prompt)
        return cls(**answers[len(prompts) - 1])
    monkeypatch.setattr(llm, "structured", fake)
    r = asyncio.run(event_results.find_release(PHILLY, lambda q, d: PHILLY_NEWS))
    assert r["status"] == "final" and r["actual"] == "2.3" and r["vs_forecast"] == "below"
    assert r["summary"] == "Factory activity slowed."            # kept from the first answer
    assert len(prompts) == 2 and "actual = '}'" in prompts[1]


def test_the_quoted_headline_rescues_a_garbled_number_without_asking_again(monkeypatch):
    calls = []

    async def fake(system, prompt, cls):
        calls.append(1)
        return cls(found=True, actual="}", vs_forecast="below", summary="s",
                   quote="Philly Fed Index Unexpectedly Decreases In December")   # no number in it
    monkeypatch.setattr(llm, "structured", fake)
    r = asyncio.run(event_results.find_release(PHILLY, lambda q, d: PHILLY_NEWS))
    assert r["status"] == "pending" and len(calls) == 2           # quote had no number: asked again, still bad
    news = [{**PHILLY_NEWS[0], "title": "Philly Fed index slips to 2.3 in December, well below the 12.3 expected"}]
    calls.clear()

    async def quoted(system, prompt, cls):
        calls.append(1)
        return cls(found=True, actual="}", vs_forecast="below", summary="s", quote=news[0]["title"])
    monkeypatch.setattr(llm, "structured", quoted)
    r = asyncio.run(event_results.find_release(PHILLY, lambda q, d: news))
    assert r["status"] == "final" and r["actual"] == "2.3" and len(calls) == 1   # 12.3 (the forecast) and 2026-style years skipped
