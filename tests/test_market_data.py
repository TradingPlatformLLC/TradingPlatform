"""Today's daily bar and the live quote come from 1-minute bars, extended hours included."""

from datetime import datetime

import pandas as pd

from backend.market_data import ET, apply_intraday


def daily(last_day="2026-12-15", close=600.0):
    idx = pd.to_datetime(["2026-12-12", last_day])
    return pd.DataFrame({"Open": [590.0, 595.0], "High": [596.0, 601.0], "Low": [589.0, 594.0],
                         "Close": [595.0, close], "Volume": [1e6, 1e6]}, index=idx)


def minutes(*rows):
    """rows: (\"YYYY-MM-DD HH:MM\", price) in New York time."""
    idx = pd.DatetimeIndex([pd.Timestamp(t, tz=ET) for t, _ in rows])
    px = [p for _, p in rows]
    return pd.DataFrame({"Open": px, "High": [p + 0.5 for p in px], "Low": [p - 0.5 for p in px],
                         "Close": px, "Volume": [1000] * len(px)}, index=idx)


def test_regular_session_adds_todays_bar_when_daily_lags():
    now = datetime(2026, 12, 16, 10, 31, tzinfo=ET)
    df, q = apply_intraday(daily(), minutes(("2026-12-16 08:00", 601.0), ("2026-12-16 09:30", 602.0),
                                             ("2026-12-16 10:30", 606.0)), now)
    assert df.index[-1] == pd.Timestamp("2026-12-16")
    last = df.iloc[-1]
    assert last["Close"] == 606.0 and last["Open"] == 602.0  # pre-market bar not in the daily bar
    assert last["High"] == 606.5 and last["Low"] == 601.5
    assert q["session"] == "regular" and q["price"] == 606.0
    assert q["ref_close"] == 600.0 and q["change_pct"] == 1.0


def test_stale_daily_bar_for_today_is_updated():
    now = datetime(2026, 12, 16, 11, 0, tzinfo=ET)
    d = daily()
    d.loc[pd.Timestamp("2026-12-16")] = {"Open": 603.0, "High": 604.0, "Low": 602.0, "Close": 603.5, "Volume": 5e5}
    df, q = apply_intraday(d, minutes(("2026-12-16 09:30", 603.0), ("2026-12-16 10:59", 597.0)), now)
    assert len(df) == 3 and df.iloc[-1]["Close"] == 597.0
    assert df.iloc[-1]["Open"] == 603.0 and df.iloc[-1]["High"] == 604.0 and df.iloc[-1]["Low"] == 596.5


def test_pre_market_quote_compares_with_previous_close_and_keeps_daily_bars():
    now = datetime(2026, 12, 16, 8, 15, tzinfo=ET)
    df, q = apply_intraday(daily(), minutes(("2026-12-15 15:59", 600.0), ("2026-12-16 08:14", 597.0)), now)
    assert df.index[-1] == pd.Timestamp("2026-12-15")      # no bar for today until the open
    assert q["session"] == "pre-market" and q["price"] == 597.0 and q["change_pct"] == -0.5


def test_after_hours_quote_compares_with_todays_close():
    now = datetime(2026, 12, 15, 17, 0, tzinfo=ET)
    df, q = apply_intraday(daily(), minutes(("2026-12-15 15:59", 600.0), ("2026-12-15 16:55", 603.0)), now)
    assert q["session"] == "after-hours" and q["ref_close"] == 600.0 and q["change_pct"] == 0.5


def test_no_intraday_data_leaves_daily_alone():
    d = daily()
    df, q = apply_intraday(d, pd.DataFrame())
    assert q is None and df.equals(d)


def test_official_daily_close_wins_once_the_session_is_over():
    now = datetime(2026, 12, 16, 17, 30, tzinfo=ET)
    d = daily()
    d.loc[pd.Timestamp("2026-12-16")] = {"Open": 603.0, "High": 604.0, "Low": 596.0, "Close": 598.12, "Volume": 9e7}
    df, q = apply_intraday(d, minutes(("2026-12-16 15:59", 598.0), ("2026-12-16 17:29", 599.0)), now)
    assert df.iloc[-1]["Close"] == 598.12
    assert q["session"] == "after-hours" and q["ref_close"] == 598.12


def test_intraday_candles_and_levels(monkeypatch):
    import time
    from backend import market_data as md

    rows = []
    for day, base in (("2026-12-14", 600.0), ("2026-12-15", 602.0), ("2026-12-16", 604.0)):
        for t, add in (("08:00", -2.0), ("08:01", 3.0), ("09:30", 1.0), ("09:31", 2.0), ("09:34", 0.5),
                       ("09:35", 1.5), ("15:59", 3.0), ("17:00", 4.0)):
            rows.append((f"{day} {t}", base + add))
    bars = md.normalize_intraday(minutes(*rows))
    d = daily()
    monkeypatch.setattr(md, "get_daily", lambda symbol, force=False: (d, "cache"))
    monkeypatch.setitem(md._CACHE, "SPY", (time.time(), d, None, bars))

    day = md.intraday_chart("SPY", "1d")
    candles = day["rows"]
    assert day["interval"] == "5-min" and {c["day"] for c in candles} == {"Wed 12/16"}
    first_open = next(c for c in candles if c["t"].endswith("09:30:00-05:00"))
    # the 9:30 candle holds the 9:30, 9:31 and 9:34 minutes
    assert (first_open["o"], first_open["c"], first_open["h"], first_open["l"]) == (605.0, 604.5, 606.5, 604.0)
    assert first_open["vwap"] is not None and not first_open["ext"]
    assert next(c for c in candles if c["t"].endswith("08:00:00-05:00"))["ext"] is True
    lv = day["levels"]
    assert (lv["session_high"], lv["session_low"]) == (607.5, 604.0)      # regular hours only
    assert (lv["premarket_high"], lv["premarket_low"]) == (607.5, 601.5)
    assert lv["prior_day_high"] == 601.0 and day["prev_close"] == 600.0

    week = md.intraday_chart("SPY", "5d")
    assert week["interval"] == "15-min" and not any(c["ext"] for c in week["rows"])
    assert {c["day"] for c in week["rows"]} == {"Mon 12/14", "Tue 12/15", "Wed 12/16"}
    assert week["prev_close"] == 595.0                      # close before the first session shown


def test_premarket_trading_becomes_a_provisional_bar_before_the_open():
    from datetime import datetime

    from backend.market_data import ET, with_premarket

    daily = pd.DataFrame({"Open": [100.0, 101.0], "High": [102.0, 103.0], "Low": [99.0, 100.0],
                          "Close": [101.0, 102.0], "Volume": [1e6, 1e6]},
                         index=pd.to_datetime(["2026-12-14", "2026-12-15"]))
    idx = pd.date_range("2026-12-16 04:00", "2026-12-16 08:10", freq="1min", tz=ET)
    bars = pd.DataFrame({"Open": 103.0, "High": 104.0, "Low": 102.5, "Close": 103.5, "Volume": 10.0}, index=idx)
    df, info = with_premarket(daily, bars, now=datetime(2026, 12, 16, 8, 15, tzinfo=ET))
    assert len(df) == 3 and df["Close"].iloc[-1] == 103.5 and df["High"].iloc[-1] == 104.0
    assert info["session"] == "pre-market" and info["price"] == 103.5
    assert len(daily) == 2  # the official data is untouched (grading uses it)
    # once the regular session starts, the normal intraday update takes over
    df, info = with_premarket(daily, bars, now=datetime(2026, 12, 16, 9, 45, tzinfo=ET))
    assert info is None and len(df) == 2


def test_each_chart_gets_its_own_technical_breakdown(monkeypatch):
    import dataclasses

    from backend import market_data

    monkeypatch.setattr(market_data, "settings", dataclasses.replace(market_data.settings, demo_mode=True))
    vix = market_data.demo_series("^VIX")
    day = market_data.frame_technicals("SPY", "1d", vix)
    week = market_data.frame_technicals("SPY", "5d", vix)
    for f, ret_name, prior in ((day, "1-hour", "prior-day"), (week, "1-day", "prior-week")):
        assert len(f["components"]) == 5 and -100 <= f["score"] <= 100
        short = next(c for c in f["components"] if c["key"] == "short_term")
        assert ret_name in short["name"] and any("normal" in r for r in short["reasons"])
        sr = next(c for c in f["components"] if c["key"] == "support_resistance")
        assert "52-week" not in " ".join(sr["reasons"])
        assert all(c["reasons"][-1].startswith("Total") for c in f["components"])
        assert "history" not in f and f["as_of"]
    # the 1-day chart scores 5-minute bars, the 1-week chart 15-minute bars
    assert pd.Timestamp(day["as_of"]).minute % 5 == 0 and pd.Timestamp(week["as_of"]).minute % 15 == 0
    # intraday bar-by-bar wording, not "yesterday"
    mom = next(c for c in day["components"] if c["key"] == "momentum")
    assert "previous 5-min bar" in " ".join(mom["reasons"])


def test_half_day_close_ignores_after_hours_trades():
    # Christmas Eve closes at 1:00 PM: a 2:30 PM trade is after-hours, not the close
    now = datetime(2026, 12, 24, 13, 5, tzinfo=ET)
    df, _ = apply_intraday(daily("2026-12-23"), minutes(("2026-12-24 09:30", 602.0), ("2026-12-24 12:59", 604.0),
                                                        ("2026-12-24 14:30", 610.0)), now)
    assert df.iloc[-1]["Close"] == 604.0
