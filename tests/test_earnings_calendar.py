"""Earnings of SPY's top 50 holdings: dates, report times, estimates and the reaction day."""

import asyncio
import sys
import types
from datetime import date, datetime, timedelta

import pytest

from backend import calendar_service, catalyst_schedule, event_results, storage
from backend.spy_holdings import TOP_HOLDINGS, importance

ET = calendar_service.ET
D = date(2026, 12, 17)  # a Thursday


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)


def ts(h, m, d=D):
    return int(datetime(d.year, d.month, d.day, h, m, tzinfo=ET).timestamp())


def test_top_50_with_weights_and_tiers():
    assert len(TOP_HOLDINGS) == 50 and calendar_service.EARNINGS_TICKERS[0] == "NVDA"
    assert importance(7.0) == "high" and importance(0.8) == "medium" and importance(0.3) == "low"


def test_report_time_before_open_after_close_or_unknown():
    assert calendar_service.report_time({"earningsTimestampStart": ts(7, 0)}, D) == ("before-open", "7:00 AM ET · before the open")
    assert calendar_service.report_time({"earningsTimestamp": ts(16, 5)}, D) == ("after-close", "4:05 PM ET · after the close")
    assert calendar_service.report_time({"earningsTimestamp": ts(16, 5), "isEarningsDateEstimate": True}, D) == ("", "")
    assert calendar_service.report_time({"earningsTimestamp": ts(0, 0)}, D) == ("", "")              # no real time
    assert calendar_service.report_time({"earningsTimestamp": ts(16, 5, D + timedelta(days=1))}, D) == ("", "")
    assert calendar_service.report_time({}, D) == ("", "")


def test_earnings_event_carries_weight_time_and_estimates():
    cal = {"Earnings Date": [D], "Earnings Average": 1.234, "Revenue Average": 57.1e9}
    e = calendar_service.earnings_event("NVDA", cal, {"earningsTimestamp": ts(16, 20)}, D)
    assert e["title"] == "NVDA earnings" and e["importance"] == "high" and e["weight"] == 7.0
    assert e["session"] == "after-close" and e["time_et"].startswith("4:20 PM ET")
    assert e["forecast"] == "EPS $1.23" and "Revenue estimate $57.1B" in e["notes"] and "about 7.0% of SPY" in e["notes"]
    small = calendar_service.earnings_event("UBER", {"Earnings Date": [D, D + timedelta(days=1)]}, None, D)
    assert small["importance"] == "low" and small["date_estimated"] and "estimate" in small["notes"]
    assert calendar_service.earnings_event("NVDA", {"Earnings Date": [D - timedelta(days=1)]}, None, D) is None


def test_fetch_reads_each_company(monkeypatch):
    class Ticker:
        def __init__(self, sym):
            self.sym = sym

        @property
        def calendar(self):
            if self.sym == "BAD":
                raise OSError("nope")
            return {"Earnings Date": [date(2099, 1, 5)], "Earnings Average": 2.0}

        @property
        def info(self):
            return {"earningsTimestamp": int(datetime(2099, 1, 5, 7, 30, tzinfo=ET).timestamp())}
    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=Ticker))
    out = calendar_service.fetch_earnings(["JPM", "BAD"])
    assert [e["symbol"] for e in out] == ["JPM"] and out[0]["session"] == "before-open"
    with pytest.raises(RuntimeError):
        calendar_service.fetch_earnings(["BAD"])


def ev(d, sym, session="", weight=None):
    w = weight if weight is not None else TOP_HOLDINGS[sym][1]
    return {"date": d, "title": f"{sym} earnings", "category": "earnings", "importance": importance(w),
            "time_et": "", "session": session, "symbol": sym, "weight": w, "eps_estimate": 1.0}


NOW = datetime(2026, 12, 17, 8, 0, tzinfo=ET)
COV = {"econ_ok": True, "earnings_ok": True, "problems": []}


def test_the_reaction_day_follows_the_report_time():
    # yesterday before the open: that was yesterday's reaction, not today's
    plans = catalyst_schedule.build([ev("2026-12-16", "JPM", "before-open")], COV, NOW)["categories"]
    assert plans["earnings"]["mode"] == "off_day"
    # yesterday after the close: today reacts
    plans = catalyst_schedule.build([ev("2026-12-16", "NVDA", "after-close")], COV, NOW)["categories"]
    assert plans["earnings"]["mode"] == "release"
    # today before the open: today reacts
    plans = catalyst_schedule.build([ev("2026-12-17", "WMT", "before-open")], COV, NOW)["categories"]
    assert plans["earnings"]["mode"] == "release"
    # a small holding doesn't make it a release day on its own, but is in the week's summary
    plans = catalyst_schedule.build([ev("2026-12-17", "UBER", "before-open")], COV, NOW)["categories"]
    assert plans["earnings"]["mode"] == "off_day" and "UBER today before the open" in plans["earnings"]["week_note"]


def test_week_summary_adds_up_the_weight():
    note = catalyst_schedule.earnings_week([ev("2026-12-18", "AAPL", "after-close"), ev("2026-12-17", "JPM", "before-open"),
                                            ev("2027-01-20", "MSFT")], NOW)
    assert note.startswith("Earnings in the next 7 days: 2 of SPY's top 50 holdings, together about 8% of SPY")
    assert note.index("JPM today before the open") < note.index("AAPL Fri Dec 18 after the close")
    assert "MSFT" not in note and "EPS est $1.00" in note
    assert catalyst_schedule.earnings_week([], NOW).startswith("No top-50")


def test_small_companies_results_are_looked_up_at_the_report_time():
    e = {**ev("2026-12-17", "UBER", "before-open"), "time_et": "7:00 AM ET · before the open", "source": "yfinance"}
    assert event_results.due([e], datetime(2026, 12, 17, 6, 50, tzinfo=ET)) == []
    assert event_results.due([e], datetime(2026, 12, 17, 7, 15, tzinfo=ET)) == [e]


def test_the_quick_refresh_keeps_the_earnings_and_they_refresh_about_daily(monkeypatch):
    monkeypatch.setattr(calendar_service, "fetch_econ_week", lambda: [])
    monkeypatch.setattr(calendar_service, "fetch_earnings", lambda: [{**ev("2099-01-05", "NVDA"), "source": "yfinance"}])
    assert calendar_service.earnings_due()
    asyncio.run(calendar_service.refresh_earnings())
    assert not calendar_service.earnings_due()
    checked = storage.load("calendar")["earnings_checked_at"]

    def boom():
        raise AssertionError("not fetched on a quick refresh")
    monkeypatch.setattr(calendar_service, "fetch_earnings", boom)
    out = asyncio.run(calendar_service.refresh(with_earnings=False))
    assert [e["title"] for e in out["fetched_events"]] == ["NVDA earnings"] and out["earnings_checked_at"] == checked
    later = datetime.now(ET) + timedelta(hours=calendar_service.EARNINGS_REFRESH_HOURS + 1)
    assert calendar_service.earnings_due(later)


def test_a_failed_earnings_lookup_keeps_the_dates_it_had(monkeypatch):
    storage.save("calendar", {"fetched_events": [{**ev("2099-01-05", "NVDA"), "source": "yfinance"}],
                              "earnings_checked_at": "2026-12-15T08:00:00-05:00", "earnings_tickers": 50})

    def boom():
        raise RuntimeError("Yahoo down")
    monkeypatch.setattr(calendar_service, "fetch_earnings", boom)
    with pytest.raises(RuntimeError):
        asyncio.run(calendar_service.refresh_earnings())
    stored = storage.load("calendar")
    assert [e["title"] for e in stored["fetched_events"]] == ["NVDA earnings"]
    assert stored["earnings_checked_at"] == "2026-12-15T08:00:00-05:00" and stored["errors"] == ["earnings: Yahoo down"]


def test_an_older_list_of_companies_is_refreshed_right_away():
    storage.save("calendar", {"fetched_events": [], "earnings_checked_at": datetime.now(ET).isoformat()})
    assert calendar_service.earnings_due()          # saved by the 16-company version
