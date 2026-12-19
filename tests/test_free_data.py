"""World markets, intraday checkpoints and the model picker."""

import asyncio
import sys
import types
from datetime import datetime

import pandas as pd
import pytest

from backend import breadth, learning, storage, user_settings, world
from backend.learning import ET
from tests.test_learning import cats


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    world._cache.clear()


# ---------------------------------------------------------------- world markets

QUOTES = {"ES=F": {"price": 6850.0, "prev_close": 6830.0, "change_pct": 0.293, "time": None},
          "NQ=F": {"price": 25400.0, "prev_close": 25500.0, "change_pct": -0.392, "time": None},
          "^TNX": {"price": 4.12, "prev_close": 4.15, "change_pct": -0.723, "time": None}}


def test_world_rows_lines_and_futures(monkeypatch):
    monkeypatch.setattr(breadth, "_changes", lambda symbols: QUOTES)
    data = world.fetch(force=True)
    rows = {r["symbol"]: r for r in data["markets"]}
    assert list(rows) == ["ES=F", "NQ=F", "^TNX"]               # in MARKETS order, missing ones skipped
    assert rows["^TNX"]["change_bp"] == -3.0
    lines = world.summary_lines(data)
    assert lines[1] == "- US futures: S&P 500 futures +0.29%, Nasdaq 100 futures -0.39%"
    assert "10-year Treasury yield 4.12% (-3 bp)" in lines[2]
    assert world.futures_line(data) == "Futures: S&P +0.29% · Nasdaq -0.39%"


def test_world_keeps_the_last_reading_when_a_download_fails(monkeypatch):
    monkeypatch.setattr(breadth, "_changes", lambda symbols: QUOTES)
    first = world.fetch(force=True)

    def offline(symbols):
        raise OSError("down")
    monkeypatch.setattr(breadth, "_changes", offline)
    assert world.fetch(force=True) == first
    world._cache.clear()
    assert world.fetch(force=True) == {} and world.summary_lines({}) == [] and world.futures_line(None) is None


def _bars(days, closes):
    return pd.DataFrame({"Close": closes}, index=pd.to_datetime(days))


def test_changes_compare_with_the_session_before_the_latest(monkeypatch):
    """Before the open today's daily bar isn't there yet: the change is against yesterday's close.
    Tokyo already trading tomorrow's session in the US evening is compared with its own last close."""
    from backend import breadth as real
    import importlib

    real = importlib.reload(real)  # the un-stubbed _changes
    today = datetime.now(ET).date()
    d = [str((pd.Timestamp(today) - pd.Timedelta(days=k)).date()) for k in (2, 1, 0, -1)]
    daily = pd.concat({"ES=F": _bars(d[:2], [100.0, 102.0]),        # no bar for today yet
                       "^N225": _bars(d[1:], [200.0, 210.0, 220.0])}, axis=1)  # a bar for tomorrow already
    minute = pd.concat({"ES=F": _bars([f"{d[2]} 08:00"], [103.02]),
                        "^N225": _bars([f"{d[3]} 01:00"], [231.0])}, axis=1)
    calls = iter([daily, minute])
    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(download=lambda *a, **k: next(calls)))
    out = real._changes(["ES=F", "^N225"])
    assert out["ES=F"]["prev_close"] == 102.0 and out["ES=F"]["change_pct"] == pytest.approx(1.0)
    assert out["^N225"]["prev_close"] == 210.0 and out["^N225"]["change_pct"] == pytest.approx(10.0)


def test_sentiment_is_scored_with_market_numbers_even_without_new_headlines(monkeypatch):
    from backend import news_agent

    monkeypatch.setattr(breadth, "_changes", lambda symbols: QUOTES)
    seen = {}

    def fake_collect(cat):
        return [], []

    async def fake_structured(system, prompt, cls, retries=2):
        seen["prompt"] = prompt
        return cls.model_validate({"score": 20, "confidence": 0.6, "headline": "futures up",
                                   "rationale": "x", "key_events": []})

    monkeypatch.setattr(news_agent.news_sources, "collect", fake_collect)
    monkeypatch.setattr(news_agent.llm, "structured", fake_structured)
    cat = next(c for c in news_agent.CATEGORIES if c.key == news_agent.MARKET_NUMBERS_FOR)
    now = datetime(2026, 12, 15, 8, 0, tzinfo=ET)
    prev = {"score": 5, "confidence": 0.5, "headline": "old", "rationale": "calm", "sources": []}
    res = asyncio.run(news_agent._score_category(cat, now, asyncio.Semaphore(1), {}, None, prev, now))
    assert "S&P 500 futures +0.29%" in seen["prompt"] and "- none found" in seen["prompt"]
    assert res["score"] == 20


# ---------------------------------------------------------------- checkpoints

def scan(hhmm, price, **scores):
    tech = {"score": 0.0, "price": price, "indicators": {"vix": 15.87}}
    return learning.record_prediction({"categories": cats(**scores)}, tech, learning.load_model(),
                                      now=datetime.fromisoformat(f"2026-12-15T{hhmm}:00").replace(tzinfo=ET))


def day_bars(open_, close):
    idx = pd.to_datetime(["2026-12-14", "2026-12-15"])
    return pd.DataFrame({"Open": [600, open_], "High": [600, open_], "Low": [600, close],
                         "Close": [600, close], "Volume": [1, 1]}, index=idx)


def test_later_scans_become_checkpoints_spaced_out():
    scan("08:45", 600)
    assert scan("10:00", 601, geopolitics=-50)["checkpoint"] is True
    assert scan("10:10", 601)["checkpoint"] is False                # within 20 minutes of the last one
    assert scan("10:30", 599)["checkpoint"] is True
    day = storage.load("predictions")[0]
    assert [c["scanned_at"][11:16] for c in day["checkpoints"]] == ["10:00", "10:30"]
    assert day["checkpoints"][0]["categories"][0]["key"] and day["checkpoints"][0]["outcome"] is None


def test_checkpoints_stop_at_the_maximum(monkeypatch):
    monkeypatch.setattr(learning, "MAX_CHECKPOINTS", 2)
    scan("08:45", 600)
    assert [scan(t, 600)["checkpoint"] for t in ("10:00", "10:30", "11:00")] == [True, True, False]


def test_checkpoint_steps_are_smaller_than_a_day():
    assert learning.checkpoint_scale({"checkpoints": [{}]}) == 0.25
    assert learning.checkpoint_scale({"checkpoints": [{}] * 6}) == 0.125
    assert learning.checkpoint_scale({}) == 0.0


def test_checkpoints_are_graded_on_the_move_after_them_and_learned_from():
    scan("08:45", 600)
    scan("11:00", 594, geopolitics=-70)       # war news at 11, SPY already down to 594
    learning.update(day_bars(600, 588), data_is_real=True, now=datetime(2026, 12, 16, 9, 0, tzinfo=ET))
    day = storage.load("predictions")[0]
    cp = day["checkpoints"][0]
    assert cp["outcome"]["after_scan"]["from"] == 594.0
    assert cp["outcome"]["after_scan"]["return_pct"] == pytest.approx(-1.01, abs=0.01)
    assert cp["outcome"]["judged_score"] < 0 and cp["learned"]
    model = learning.load_model()
    assert model["updates"] == 1                                   # a checkpoint isn't counted as a day
    assert sum(1 for e in model["log"] if e.get("checkpoint")) == 1
    st = learning.stats(learning.load_preds())
    assert st["checkpoints"]["count"] == 1


def test_rebuilding_the_learning_replays_the_checkpoints():
    scan("08:45", 600)
    scan("11:00", 594, geopolitics=-70)
    learning.update(day_bars(600, 588), data_is_real=True, now=datetime(2026, 12, 16, 9, 0, tzinfo=ET))
    before = learning.load_model()
    rebuilt = learning.rebuild_model(learning.load_preds())
    assert rebuilt["updates"] == before["updates"]
    for k, m in before["multipliers"].items():
        assert rebuilt["multipliers"][k] == pytest.approx(m)
    assert before["multipliers"]["geopolitics"]["neg"] > 1      # the checkpoint's step is in it


# ---------------------------------------------------------------- the model picker

def test_the_chosen_model_is_used_and_the_default_clears_it():
    from backend import llm
    from backend.config import settings

    assert llm.model_name() == settings.ollama_model
    user_settings.update({"ai_model": "qwen3:14b"})
    assert llm.model_name() == "qwen3:14b"
    user_settings.update({"ai_model": settings.ollama_model})
    assert user_settings.get()["ai_model"] == "" and llm.model_name() == settings.ollama_model
    with pytest.raises(ValueError):
        user_settings.update({"ai_model": "rm -rf /"})


def test_only_suggested_models_can_be_downloaded():
    from backend import ai_models

    with pytest.raises(ValueError):
        ai_models.start_pull("something-else:70b")
