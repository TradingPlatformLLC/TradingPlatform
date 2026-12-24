"""Treasury yields: a stuck 2-year gives way to the 5-year, and today's price beats yesterday's minute bars."""

import importlib
import sys
import types
from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from backend import breadth

TODAY = date(2026, 12, 24)


def q(day, prev):
    return {"date": f"2026-12-{day}", "prev_date": f"2026-12-{prev}"}


@pytest.mark.parametrize("two, five, picked", [
    (q(24, 23), q(24, 23), "2YY=F"),       # both current: the 2-year
    (q(21, 21), q(24, 23), "^FVX"),        # stuck since Monday
    (q(24, 21), q(24, 23), "^FVX"),        # traded today, but its change would cover 3 days
    (q(23, 22), None, "2YY=F"),
    (None, q(24, 23), "^FVX"),
    (q(10, "09"), q(11, 10), None),        # neither is recent
    (None, None, None),
])
def test_which_yield_is_used(two, five, picked):
    ch = {s: v for s, v in (("2YY=F", two), ("^FVX", five)) if v}
    assert breadth._pick_yield(ch, TODAY) == picked


def _bars(days, closes):
    return pd.DataFrame({"Close": closes}, index=pd.to_datetime(days))


def test_todays_daily_price_beats_yesterdays_minute_bars(monkeypatch):
    real = importlib.reload(breadth)       # the un-stubbed _changes
    now = datetime.now(real.ET)
    days = [str(now.date() - timedelta(days=k)) for k in (2, 1, 0)]
    old = pd.Timestamp(now - timedelta(hours=25))
    daily = pd.concat({"^FVX": _bars(days, [4.90, 4.87, 4.82]), "SPY": _bars(days, [730.0, 735.0, 737.0])}, axis=1)
    minute = pd.concat({"^FVX": _bars([old], [4.87]), "SPY": _bars([pd.Timestamp(now)], [738.0])}, axis=1)
    calls = iter([daily, minute])
    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(download=lambda *a, **k: next(calls)))
    out = real._changes(["^FVX", "SPY"])
    assert out["^FVX"]["price"] == 4.82 and out["^FVX"]["prev_close"] == 4.87
    assert out["^FVX"]["date"] == days[2] and out["^FVX"]["prev_date"] == days[1]
    assert out["SPY"]["price"] == 738.0     # current minute bars still win
