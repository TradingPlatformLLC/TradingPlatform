"""Yahoo (yfinance) calls never overlap, and a missing 1-minute download is retried once."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from backend import main, market_data, news_sources


def test_yahoo_calls_run_one_at_a_time(monkeypatch):
    import yfinance

    active, peak = [0], [0]
    guard = threading.Lock()

    class FakeTicker:
        def __init__(self, symbol):
            pass

        def _busy(self):
            with guard:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            time.sleep(0.02)
            with guard:
                active[0] -= 1

        @property
        def news(self):
            self._busy()
            return []

        def history(self, **kw):
            self._busy()
            idx = pd.date_range("2026-12-01", periods=3)
            return pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1}, index=idx)

    monkeypatch.setattr(yfinance, "Ticker", FakeTicker)
    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs = [pool.submit(news_sources.yahoo_news, "NVDA") for _ in range(6)]
        jobs += [pool.submit(market_data._download, "SPY") for _ in range(2)]
        for j in jobs:
            j.result()
    assert peak[0] == 1


def test_missing_intraday_is_retried_once_and_the_reason_kept(monkeypatch):
    daily = market_data.demo_series("SPY")
    calls = {"download": 0}
    state = {"intraday": False}

    def fake_get_daily(symbol, force=False):
        if force and symbol == "SPY":
            calls["download"] += 1
            state["intraday"] = calls["download"] >= 2  # the first download comes back without 1-minute bars
        return daily, "live"

    monkeypatch.setattr(main, "get_daily_now", lambda s, f=False: (fake_get_daily(s, f)[0], "live", None))
    monkeypatch.setattr(main, "get_daily", fake_get_daily)
    monkeypatch.setattr(main, "latest_quote", lambda s: None)
    monkeypatch.setattr(main.time, "sleep", lambda s: None)
    monkeypatch.setattr(main.volatility, "vix_family", lambda vix, force=False: {})
    monkeypatch.setattr(main.volatility, "expected_move", lambda *a, **k: None)
    monkeypatch.setattr(market_data, "has_intraday", lambda s: state["intraday"])
    monkeypatch.setattr(main, "frame_technicals",
                        lambda s, span, vix: {"score": 12.0, "label": "Neutral"} if state["intraday"] else None)
    report = main.spy_technicals(True)
    assert calls["download"] == 2
    assert report["frames"]["1d"]["score"] == 12.0 and report["frames_missing"] == {}

    # still nothing after the retry: the reason is kept for Score History
    calls["download"], state["intraday"] = -10, False
    report = main.spy_technicals(True)
    assert report["frames"]["1d"] is None and report["frames_missing"]["1d"] == "Yahoo sent no 1-minute data"
