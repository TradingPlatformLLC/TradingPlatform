"""The scan job must end in a clear finished (or failed) state, never stuck on a step."""

import asyncio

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
    monkeypatch.setattr(main, "technical_summary", lambda t: "SPY")
    monkeypatch.setattr(main.calendar_service, "events_on", lambda d: [])
    saved = []
    monkeypatch.setattr(main, "save_scan_results", lambda brief, tech: saved.append(brief) or {})
    main.scan_state.update(running=False, status="idle")
    return saved


def test_scan_ends_finished_with_full_bar(monkeypatch, stubs):
    async def fake_scan(summary, events, progress):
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
    async def broken(summary, events, progress):
        progress(8, 10, "Writing the daily summary")
        raise RuntimeError("local model did not return valid JSON")

    monkeypatch.setattr(news_agent, "run_scan", broken)
    asyncio.run(main.run_scan_job())
    s = main.scan_state
    assert s["running"] is False and s["status"] == "failed"
    assert "valid JSON" in s["error"]
