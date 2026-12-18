"""Event-aware scanning: categories with scheduled releases are scored differently on release days and
off days, and the calendar they rely on is kept current."""

import asyncio
from datetime import datetime, timedelta, timezone

from backend import calendar_service, catalyst_schedule, learning, llm, main, news_agent, news_sources, scoring, storage
from backend.categories import CATEGORY_BY_KEY

ET = catalyst_schedule.ET
NOW = datetime(2026, 12, 17, 7, 30, tzinfo=ET)   # a Thursday, before the open
CURRENT = {"econ_ok": True, "earnings_ok": True, "problems": [], "econ_through": "2026-12-19"}


def ev(d, title, category, importance="high", time_et="8:30 AM ET", **kw):
    return {"date": d, "title": title, "category": category, "importance": importance, "time_et": time_et, **kw}


EVENTS = [
    ev("2026-12-17", "Philly Fed Manufacturing Index", "economy", "medium", forecast="-2.5", previous="-4.0"),
    ev("2026-12-17", "FOMC Member Bowman Speaks", "fed", "low", "9:00 AM ET"),
    ev("2026-12-16", "FOMC rate decision + statement", "fed", "high", "2:00 PM ET"),   # yesterday afternoon
    ev("2026-12-16", "Retail Sales m/m", "economy", "high"),                           # yesterday morning: done
    ev("2026-12-16", "NVDA earnings", "earnings", "high", ""),                         # yesterday after the close
    ev("2026-12-22", "CPI m/m", "inflation", "high", forecast="0.3%"),
]


def test_release_days_off_days_and_late_releases():
    plans = catalyst_schedule.build(EVENTS, CURRENT, NOW)["categories"]
    assert plans["economy"]["mode"] == "release"
    assert [e["title"] for e in plans["economy"]["events"]] == ["Philly Fed Manufacturing Index"]
    assert plans["economy"]["events"][0]["released"] is False
    # an FOMC decision at 2 PM yesterday and earnings after yesterday's close are today's reaction
    assert plans["fed_rates"]["mode"] == "release"
    assert plans["fed_rates"]["events"][0]["released"] is True
    assert [e["title"] for e in plans["fed_rates"]["minor"]] == ["FOMC Member Bowman Speaks"]
    assert plans["earnings"]["mode"] == "release"
    # nothing scheduled for inflation until next week
    assert plans["inflation"]["mode"] == "off_day"
    assert plans["inflation"]["upcoming"][0]["title"] == "CPI m/m"
    assert "geopolitics" not in plans   # unscheduled categories are always scored


def test_out_of_date_calendar_scores_as_usual_but_known_releases_still_count():
    stale = {"econ_ok": False, "earnings_ok": True, "problems": ["this week's economic releases haven't been fetched"]}
    plans = catalyst_schedule.build([e for e in EVENTS if e["category"] != "economy"], stale, NOW)["categories"]
    assert plans["economy"]["mode"] == "normal" and "haven't been fetched" in plans["economy"]["note"]
    assert plans["inflation"]["mode"] == "normal"
    assert plans["fed_rates"]["mode"] == "release"     # the FOMC dates are computed, always known


def test_event_lines_show_forecast_and_result():
    plan = catalyst_schedule.build(EVENTS, CURRENT, NOW)["categories"]["economy"]
    line = catalyst_schedule.event_lines(plan["events"], NOW)
    assert "Philly Fed Manufacturing Index [medium], today 8:30 AM ET (forecast -2.5, previous -4.0) – NOT released yet" in line


# ---------------------------------------------------------------- scoring per mode

def _items(*ages_h):
    return [{"title": f"story {h}h", "source": "Wire", "url": f"https://e.com/{h}",
             "published": NOW.astimezone(timezone.utc) - timedelta(hours=h), "summary": ""} for h in ages_h]


def _score(monkeypatch, key, plan_mode_events, items, model_score=30):
    prompts = []

    async def fake(system, prompt, cls, retries=2):
        prompts.append(prompt)
        return cls(score=model_score, confidence=0.7, headline="h", rationale="r", key_events=["e"])
    monkeypatch.setattr(llm, "structured", fake)
    monkeypatch.setattr(news_sources, "collect", lambda cat: (items, []))

    async def schedule():
        return catalyst_schedule.build(plan_mode_events, CURRENT, NOW)
    async def go():
        sched = asyncio.create_task(schedule())
        return await news_agent._score_category(CATEGORY_BY_KEY[key], NOW, asyncio.Semaphore(1), {}, sched)
    return asyncio.run(go()), prompts


def test_off_day_without_fresh_news_skips_the_ai(monkeypatch):
    out, prompts = _score(monkeypatch, "inflation", EVENTS, _items(30, 50))
    assert prompts == [] and out["quiet"] and out["score"] == 0 and out["mode"] == "quiet"
    assert "CPI m/m" in out["rationale"]           # says when the next release is


def test_off_day_reads_only_fresh_news_and_small_scores_are_quiet(monkeypatch):
    out, prompts = _score(monkeypatch, "inflation", EVENTS, _items(2, 30), model_score=12)
    assert "NO scheduled release" in prompts[0] and "story 2h" in prompts[0] and "story 30h" not in prompts[0]
    assert out["quiet"] and out["score"] == 0 and out["model_score"] == 12


def test_off_day_big_news_still_counts(monkeypatch):
    out, _ = _score(monkeypatch, "inflation", EVENTS, _items(2), model_score=-45)
    assert out["score"] == -45 and not out.get("quiet") and out["mode"] == "off_day"


def test_release_day_prompt_has_the_release(monkeypatch):
    out, prompts = _score(monkeypatch, "economy", EVENTS, _items(2, 30))
    assert "SCHEDULED release" in prompts[0] and "Philly Fed" in prompts[0] and "story 30h" in prompts[0]
    assert out["mode"] == "release" and out["release_events"] == ["Philly Fed Manufacturing Index"]


def test_unscheduled_categories_are_always_scored(monkeypatch):
    out, prompts = _score(monkeypatch, "geopolitics", EVENTS, _items(40), model_score=5)
    assert len(prompts) == 1 and out["score"] == 5 and out["mode"] == "always"


def test_quiet_categories_are_left_out_of_the_news_score():
    loud = [{"key": "geopolitics", "score": -60, "confidence": 0.9}]
    quiet = [{"key": k, "score": 0, "confidence": 0.0, "quiet": True} for k in ("inflation", "economy", "earnings")]
    assert scoring.news_breakdown(loud + quiet)["score"] == scoring.news_breakdown(loud)["score"]
    assert scoring.news_breakdown(quiet)["score"] == 0


# ---------------------------------------------------------------- the calendar stays current

def test_feed_keeps_fed_speeches_but_not_other_minor_releases():
    rows = [{"title": "FOMC Member Bowman Speaks", "country": "USD", "impact": "Low", "date": "2026-12-17T09:00:00-05:00"},
            {"title": "Building Permits", "country": "USD", "impact": "Low", "date": "2026-12-17T08:30:00-05:00"},
            {"title": "Core PPI m/m", "country": "USD", "impact": "High", "date": "2026-12-15T08:30:00-05:00"}]
    out = calendar_service.parse_econ_feed(rows)
    assert [(e["title"], e["importance"]) for e in out] == [("FOMC Member Bowman Speaks", "low"), ("Core PPI m/m", "high")]


def test_coverage_needs_this_weeks_releases(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    thu = NOW.date()
    assert calendar_service.week_of(thu) == ("2026-12-13", "2026-12-19")
    assert calendar_service.coverage(thu)["problems"]          # never fetched
    storage.save("calendar", {"updated_at": "2026-12-14T06:00:00-05:00", "fetched_events": [], "errors": []})
    cov = calendar_service.coverage(thu)
    assert cov["econ_ok"] and cov["econ_through"] == "2026-12-19" and not cov["problems"]
    # next Monday: last week's fetch doesn't know the new week's releases
    cov = calendar_service.coverage(thu + timedelta(days=4))
    assert not cov["econ_ok"] and not cov["earnings_ok"] and len(cov["problems"]) == 2


def test_refresh_keeps_todays_earnings_after_yahoo_moves_on(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    today = datetime.now(ET).date().isoformat()
    storage.save("calendar", {"fetched_events": [
        {"date": today, "title": "AAPL earnings", "category": "earnings", "source": "yfinance"}]})
    monkeypatch.setattr(calendar_service, "fetch_earnings", lambda: [
        {"date": "2099-01-30", "title": "AAPL earnings", "category": "earnings", "source": "yfinance"}])

    def no_feed():
        raise OSError("feed down")
    monkeypatch.setattr(calendar_service, "fetch_econ_week", no_feed)
    out = asyncio.run(calendar_service.refresh())
    assert sorted(e["date"] for e in out["fetched_events"]) == [today, "2099-01-30"]
    assert out["earnings_checked_at"] and out["econ_checked_at"] is None
    assert calendar_service.coverage()["problems"] == ["this week's economic releases haven't been fetched"]


def test_quick_update_retries_an_out_of_date_calendar_hourly(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    now = NOW.replace(hour=9)
    assert main.calendar_due(now)                                  # never fetched
    storage.save("calendar", {"updated_at": now.isoformat(), "econ_checked_at": now.isoformat(),
                              "earnings_checked_at": now.isoformat(), "fetched_events": []})
    assert not main.calendar_due(now + timedelta(hours=3))         # current: once a day is enough
    assert main.calendar_due(now + timedelta(days=1))
    storage.save("calendar", {"updated_at": now.isoformat(), "econ_checked_at": None,
                              "earnings_checked_at": now.isoformat(), "fetched_events": []})
    assert not main.calendar_due(now + timedelta(minutes=10))      # out of date: retried, but not every update
    assert main.calendar_due(now + timedelta(hours=1, minutes=5))


# ---------------------------------------------------------------- the input report

def test_input_report_skips_quiet_days_and_counts_release_days(monkeypatch):
    def rec(i, mode, score, ret):
        return {"target_date": f"2026-11-{i + 1:02d}", "news_score": score, "tech_score": 0,
                "categories": [{"key": "inflation", "score": score, "confidence": 0.8, "mode": mode,
                                **({"quiet": True} if mode == "quiet" else {})}],
                "_ret": ret}
    preds = [rec(0, "release", 40, 1.0), rec(1, "release", -40, 1.0), rec(2, "quiet", 0, -1.0), rec(3, "off_day", 30, 0.5)]
    monkeypatch.setattr(learning, "judged_move", lambda p: (p["_ret"] * 40, p["_ret"]))
    monkeypatch.setattr(learning, "is_surprise_day", lambda p: False)
    row = next(r for r in learning.input_stats(preds) if r["key"] == "cat:inflation")
    assert row["days"] == 3 and row["quiet_days"] == 1
    assert row["release_sides"] == 2 and row["release_hits"] == 1 and row["release_hit_rate"] == 50.0
    assert row["sides"] == 3 and row["hits"] == 2


def test_regional_fed_surveys_are_economic_data_not_the_fed():
    c = calendar_service._econ_category
    assert c("Philly Fed Manufacturing Index") == c("Richmond Fed Manufacturing Index") == "economy"
    assert c("FOMC Member Bowman Speaks") == c("Fed Chair Powell Speaks") == c("FOMC Meeting Minutes") == "fed"
    assert c("Core PCE Price Index m/m") == "inflation"


def test_full_scan_uses_the_schedule(monkeypatch):
    calls = []

    async def fake(system, prompt, cls, retries=2):
        if cls is news_agent.CategoryAssessment:
            calls.append(prompt)
            return cls(score=-30, confidence=0.6, headline="h", rationale="r", key_events=[])
        assert "Inflation (CPI / PPI / PCE): quiet" in prompt
        return cls(summary="s", key_takeaways=[], watch_today=[], risks=[])

    async def nothing():
        return None

    async def context():
        return "SPY", []

    async def schedule():
        return catalyst_schedule.build([e for e in EVENTS if e["category"] != "inflation"], CURRENT, datetime.now(ET))

    monkeypatch.setattr(llm, "structured", fake)
    monkeypatch.setattr(llm, "check_ready", nothing)
    monkeypatch.setattr(llm, "warm_up", nothing)
    monkeypatch.setattr(news_sources, "collect", lambda cat: (_items(40), []))  # nothing fresh
    out = asyncio.run(news_agent.run_scan(context(), None, schedule()))
    by_key = {c["key"]: c for c in out["categories"]}
    assert by_key["inflation"]["quiet"] and by_key["geopolitics"]["score"] == -30
    assert len(calls) == 8 - sum(1 for c in out["categories"] if c.get("quiet"))
    assert out["schedule"]["problems"] == []


def test_old_saved_events_are_filed_by_todays_rules(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    today = datetime.now(ET).date().isoformat()
    storage.save("calendar", {"fetched_events": [  # saved by a version that filed it under the Fed
        {"date": today, "time_et": "8:30 AM ET", "title": "Philly Fed Manufacturing Index", "category": "fed",
         "importance": "medium", "source": "econ-feed"}]})
    ev = next(e for e in calendar_service.get_events(1) if e["title"].startswith("Philly"))
    assert ev["category"] == "economy" and ev["news_category"] == "economy"
    assert "regional Federal Reserve" in ev["about"]


def test_version_endpoint():
    from fastapi.testclient import TestClient

    r = TestClient(main.app).get("/api/version").json()
    assert r["app"] == "SPY Options Desk" and r["version"] not in ("", "unknown")
