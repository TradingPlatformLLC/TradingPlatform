"""The scan job must end in a clear finished (or failed) state, never stuck on a step."""

import asyncio
from types import SimpleNamespace

import pytest

from backend import llm, main, news_agent, storage


@pytest.fixture(autouse=True)
def stubs(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    storage.save("calendar", {"updated_at": main.today_et().isoformat()})

    async def ready():
        return None

    monkeypatch.setattr(llm, "check_ready", ready)
    monkeypatch.setattr(main, "spy_technicals", lambda force=False: {"score": 10})
    monkeypatch.setattr(main, "technical_summary", lambda t, model=None: "SPY")

    async def no_forecast(brief, tech):
        return None
    monkeypatch.setattr(main, "make_day_forecast", no_forecast)

    async def no_final_grade(progress):
        return None
    monkeypatch.setattr(main, "final_grade_before_scan", no_final_grade)
    monkeypatch.setattr(main.calendar_service, "events_on", lambda d: [])
    monkeypatch.setattr(main.calendar_service, "recent_events", lambda days=3: [])
    refreshed = []

    async def no_refresh():
        refreshed.append(1)
    monkeypatch.setattr(main, "run_calendar_job", no_refresh)
    saved = []
    monkeypatch.setattr(main, "save_scan_results", lambda brief, tech, fc=None: saved.append(brief) or {})
    main.scan_state.update(running=False, status="idle")
    return saved


def test_scan_ends_finished_with_full_bar(monkeypatch, stubs):
    async def fake_scan(context, progress, schedule=None, prev=None):
        summary, events = await context
        for i in range(1, 9):
            progress(i, 10, f"Scored {i}")
        progress(8, 10, "Writing the daily summary")
        progress(9, 10, "Daily summary written")
        return {"summary": "ok"}

    monkeypatch.setattr(news_agent, "run_scan", fake_scan)
    asyncio.run(main.run_scan_job())
    s = main.scan_state
    assert s["running"] is False and s["status"] == "done" and s["error"] is None
    assert s["step"] == s["total"] == 10 and s["message"] == "Scan finished"
    assert s["finished_at"] and stubs == [{"summary": "ok"}]


def test_scan_failure_is_reported(monkeypatch):
    async def broken(context, progress, schedule=None, prev=None):
        context.close()
        progress(8, 10, "Writing the daily summary")
        raise RuntimeError("local model did not return valid JSON")

    monkeypatch.setattr(news_agent, "run_scan", broken)
    asyncio.run(main.run_scan_job())
    s = main.scan_state
    assert s["running"] is False and s["status"] == "failed"
    assert "valid JSON" in s["error"]



REAL_FINAL_GRADE_BEFORE_SCAN = main.final_grade_before_scan  # the fixture stubs it for the other tests
REAL_TECHNICAL_SUMMARY = main.technical_summary  # the fixture stubs it out for the scan-job tests


def test_briefing_gets_all_three_charts_and_the_learned_mix():
    from backend import learning, user_settings
    from backend.market_data import demo_series
    from backend.technicals import analyze

    user_settings.update({"trade_style": "0dte"})
    tech = analyze(demo_series("SPY"), demo_series("^VIX")).to_dict()
    tech["frames"] = {"1d": {**tech, "score": 55.0, "label": "Bullish"}, "5d": None}
    text = REAL_TECHNICAL_SUMMARY(tech, learning.default_model())
    assert "### 1 Day chart" in text and "### 120 Sessions chart" in text and "### 1 Week" not in text
    assert "learned chart mix 1 Day +55 x 62%" in text   # 0DTE 50/20/30 over the two charts with a score
    assert "trades 0DTE" in text


def test_every_full_scan_refreshes_the_calendar_and_looks_up_results(monkeypatch, stubs):
    from backend import event_results

    calls = []

    async def fake_fill(events, now=None):
        calls.append("fill")
        return {"earnings": 1, "releases": 2}

    async def fake_scan(context, progress=None, schedule=None, prev=None):
        await context
        return {"generated_at": "2026-12-16T09:00:00-05:00", "categories": []}
    monkeypatch.setattr(event_results, "fill_all", fake_fill)
    monkeypatch.setattr(news_agent, "run_scan", fake_scan)
    asyncio.run(main.run_scan_job())
    assert calls == ["fill"] and main.scan_state["results_found"] == {"earnings": 1, "releases": 2}


def test_a_running_scan_can_be_stopped_and_saves_nothing(monkeypatch, stubs):
    started, cancelled = asyncio.Event(), []

    async def slow_scan(context, progress=None, schedule=None, prev=None):
        started.set()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.append(True)
            context.close()
            raise
    monkeypatch.setattr(news_agent, "run_scan", slow_scan)

    async def go():
        job = asyncio.create_task(main.run_scan_job("auto"))
        await started.wait()
        assert main.stop_scan() == "stopped"
        await job  # whoever started the scan carries on normally
        return job

    job = asyncio.run(go())
    assert not job.cancelled() and cancelled == [True]
    assert main.scan_state["status"] == "stopped" and not main.scan_state["running"]
    assert stubs == []  # nothing saved
    assert main.stop_scan() == "not running"


def test_a_scan_that_is_saving_is_not_stopped(monkeypatch, stubs):
    main.scan_state.update(running=True, saving=True)
    main._scan_task["task"] = SimpleNamespace(done=lambda: False, cancel=lambda: None)
    try:
        assert main.stop_scan() == "saving"
    finally:
        main._scan_task["task"] = None
        main.scan_state.update(running=False, saving=False)


def test_stopping_run_scan_cancels_its_ai_calls(monkeypatch):
    from datetime import datetime, timezone

    from backend import news_sources

    running, cancelled = [], []

    async def hang(system, prompt, cls, retries=2):
        running.append(1)
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.append(1)
            raise

    async def nothing():
        return None
    monkeypatch.setattr(news_sources, "collect", lambda cat: ([{"title": "t", "source": "s", "url": "u",
                                                                "published": datetime.now(timezone.utc), "summary": ""}], []))
    monkeypatch.setattr(llm, "structured", hang)
    monkeypatch.setattr(llm, "warm_up", nothing)

    async def go():
        async def ctx():
            return "SPY", []
        scan = asyncio.create_task(news_agent.run_scan(ctx()))
        while not running:
            await asyncio.sleep(0.01)
        scan.cancel()
        try:
            await scan
        except asyncio.CancelledError:
            pass
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert running and len(cancelled) == len(running)


def test_the_first_scan_of_the_day_saves_a_close_forecast(monkeypatch, stubs):
    got = {}

    async def fc(brief, tech):
        return {"change_pct": 0.4}
    monkeypatch.setattr(main, "make_day_forecast", fc)
    monkeypatch.setattr(main, "save_scan_results", lambda brief, tech, f=None: got.setdefault("fc", f) or {})

    async def fake_scan(context, progress=None, schedule=None, prev=None):
        await context
        return {"generated_at": "2026-12-16T09:00:00-05:00", "categories": []}
    monkeypatch.setattr(news_agent, "run_scan", fake_scan)
    asyncio.run(main.run_scan_job())
    assert got["fc"] == {"change_pct": 0.4} and main.scan_state["forecast"] == {"change_pct": 0.4}


def test_a_scan_after_the_close_runs_the_final_grade_first(monkeypatch):
    import backend.main as m
    from backend import learning
    order = []

    async def grade():
        order.append("final grade")
        return 1
    monkeypatch.setattr(m, "run_final_grade", grade)
    monkeypatch.setattr(learning, "request_early_grade", lambda now=None: m.datetime.now(m.ET) - m.timedelta(minutes=1))
    monkeypatch.setattr(learning, "final_grade_waiting", lambda now=None: True)
    steps = []
    m.scan_state.update(final_graded=None, final_grade_at=None)
    asyncio.run(REAL_FINAL_GRADE_BEFORE_SCAN(lambda s, t, msg: steps.append(msg)))
    assert order == ["final grade"] and m.scan_state["final_graded"] == 1 and m.grade_state["day"] == m.today_et()
    assert "Final grade" in steps[0]
    # closed less than 15 minutes ago: not yet, and the scan bar says when
    order.clear()
    later = m.datetime.now(m.ET) + m.timedelta(minutes=10)
    monkeypatch.setattr(learning, "request_early_grade", lambda now=None: later)
    asyncio.run(REAL_FINAL_GRADE_BEFORE_SCAN(lambda *a: None))
    assert order == [] and m.scan_state["final_grade_at"] == later.isoformat()
    # nothing waiting (already graded, or no prediction today): nothing to do
    monkeypatch.setattr(learning, "request_early_grade", lambda now=None: m.datetime.now(m.ET))
    monkeypatch.setattr(learning, "final_grade_waiting", lambda now=None: False)
    asyncio.run(REAL_FINAL_GRADE_BEFORE_SCAN(lambda *a: None))
    assert order == []
