"""Quick updates between full scans: no AI, only new headlines and fresh data."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from backend import llm, main, news_watch, storage

NOW = datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc)


def item(title, minutes_ago):
    return {"title": title, "source": "Wire", "url": f"https://e.com/{abs(hash(title))}",
            "published": NOW - timedelta(minutes=minutes_ago), "summary": ""}


def brief_at(minutes_ago):
    return {"generated_at": (NOW - timedelta(minutes=minutes_ago)).isoformat(),
            "categories": [{"key": "geopolitics", "sources": [{"title": "Old war story", "url": "u"}],
                            "key_events": ["Already  covered   STORY"]}]}


def test_only_headlines_after_the_scan_count_as_new():
    def collect(cat):
        if cat.key == "geopolitics":
            return [item("Ceasefire talks collapse", 10), item("Old war story", 5),
                    item("already covered story", 3), item("Yesterday's news", 300),
                    {**item("No date", 1), "published": None}], []
        return [], ["google:x: URLError"] if cat.key == "policy" else []

    w = news_watch.check(brief_at(60), now=NOW, collect=collect)
    geo = w["categories"]["geopolitics"]
    assert geo["count"] == 1 and geo["items"][0]["title"] == "Ceasefire talks collapse"
    assert w["total_new"] == 1 and w["failed_sources"] == 1
    assert w["since"] == brief_at(60)["generated_at"]


@pytest.fixture
def app_state(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    main.scan_state.update(running=False, status="idle")
    main.quick_state.update(running=False, last_run=None, error=None)
    calls = []

    async def no_ai(*a, **k):
        raise AssertionError("a quick update must not call the AI")

    monkeypatch.setattr(llm, "structured", no_ai)
    monkeypatch.setattr(main, "spy_technicals", lambda force=False: calls.append(("spy", force)) and {})
    monkeypatch.setattr(main, "grade_predictions", lambda: calls.append("grade") or 0)

    async def cal():
        calls.append("calendar")

    monkeypatch.setattr(main, "run_calendar_job", cal)
    monkeypatch.setattr(news_watch, "check", lambda brief: calls.append("news") or {"since": brief["generated_at"]})
    return calls


def test_quick_update_refreshes_everything_without_ai(app_state):
    storage.save("brief_latest", {"generated_at": datetime.now(main.ET).isoformat(), "categories": []})
    asyncio.run(main.run_quick_update())
    assert app_state == [("spy", True), "calendar", "grade", "news"]
    assert main.quick_state["last_run"] and main.quick_state["error"] is None
    assert main.current_news_watch(storage.load("brief_latest")) is not None


def test_old_headline_check_is_dropped_after_a_new_full_scan(app_state):
    storage.save("news_watch", {"since": "2026-12-15T09:00:00-05:00"})
    assert main.current_news_watch({"generated_at": "2026-12-16T09:00:00-05:00"}) is None


@pytest.mark.parametrize("age_min, expect_full", [(None, True), (180, True), (20, False)])
def test_startup_runs_full_scan_unless_one_just_ran(app_state, monkeypatch, age_min, expect_full):
    if age_min is not None:
        storage.save("brief_latest", {"generated_at": (datetime.now(main.ET) - timedelta(minutes=age_min)).isoformat(),
                                      "categories": []})
    ran = []

    async def full(trigger="manual"):
        ran.append("full")
        assert trigger == "start-up"

    async def quick():
        ran.append("quick")

    monkeypatch.setattr(main, "run_scan_job", full)
    monkeypatch.setattr(main, "run_quick_update", quick)
    monkeypatch.setattr(main.learning, "prediction_blocked", lambda now: None)   # in the session
    monkeypatch.setattr(main, "settings", main.settings.__class__(**{**main.settings.__dict__,
                        "scan_on_start": True, "demo_mode": False, "quick_update_minutes": 0}))
    asyncio.run(main.startup_tasks())
    assert ran == (["full"] if expect_full else ["quick"])
    if not expect_full:
        assert main.scan_state["status"] == "skipped" and "20 min ago" in main.scan_state["message"]


@pytest.mark.parametrize("pending,expect", [(True, ["full"]), (False, ["quick"])])
def test_after_the_close_startup_scans_only_for_a_missing_final_grade(app_state, monkeypatch, pending, expect):
    storage.save("brief_latest", {"generated_at": (datetime.now(main.ET) - timedelta(hours=5)).isoformat(),
                                  "categories": []})
    ran = []

    async def full(trigger="manual"):
        ran.append("full")

    async def quick():
        ran.append("quick")

    monkeypatch.setattr(main, "run_scan_job", full)
    monkeypatch.setattr(main, "run_quick_update", quick)
    monkeypatch.setattr(main.learning, "prediction_blocked", lambda now: "closed")
    monkeypatch.setattr(main.learning, "final_grade_pending", lambda now: pending)
    monkeypatch.setattr(main, "settings", main.settings.__class__(**{**main.settings.__dict__,
                        "scan_on_start": True, "demo_mode": False, "quick_update_minutes": 0}))
    asyncio.run(main.startup_tasks())
    assert ran == expect
    if not pending:
        assert main.scan_state["status"] == "skipped" and "market is closed" in main.scan_state["message"]


def test_quick_update_runs_while_a_full_scan_is_going(app_state):
    storage.save("brief_latest", {"generated_at": datetime.now(main.ET).isoformat(), "categories": []})
    main.scan_state.update(running=True, status="running")
    try:
        asyncio.run(main.run_quick_update())
    finally:
        main.scan_state.update(running=False, status="idle")
    assert ("spy", True) in app_state and "news" in app_state


def test_slow_step_times_out_instead_of_hanging(app_state, monkeypatch):
    import time as _t

    storage.save("brief_latest", {"generated_at": datetime.now(main.ET).isoformat(), "categories": []})
    monkeypatch.setattr(main, "QUICK_STEP_TIMEOUT", 0.2)
    monkeypatch.setattr(news_watch, "check", lambda brief: _t.sleep(1) or {"since": brief["generated_at"]})
    asyncio.run(main.run_quick_update())
    assert main.quick_state["running"] is False
    assert "timed out" in (main.quick_state["error"] or "")
    assert storage.load("news_watch") is None


def test_status_endpoint_reports_both_jobs():
    from fastapi.testclient import TestClient

    main.quick_state.update(running=True, step="Checking headlines")
    try:
        body = TestClient(main.app).get("/api/status").json()
    finally:
        main.quick_state.update(running=False, step="")
    assert body["quick"]["running"] is True and body["quick"]["step"] == "Checking headlines"
    assert "running" in body["scan"]
