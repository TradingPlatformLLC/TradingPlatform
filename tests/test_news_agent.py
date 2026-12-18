"""Exercise the scan pipeline with the news sources and the Ollama calls stubbed out (no network)."""
import asyncio
from datetime import datetime, timedelta, timezone

from backend import llm, news_agent, news_sources
from backend.categories import CATEGORIES


def test_run_scan_pipeline(monkeypatch):
    def fake_collect(cat):
        if cat.key == "policy":
            return [], ["google:x: URLError"]
        return [{"title": f"{cat.key} headline", "source": "Reuters", "url": "https://e.com/a",
                 "published": datetime.now(timezone.utc), "summary": ""}], []

    async def fake_ready():
        return None

    async def fake_structured(system, prompt, model_cls, retries=2):
        if model_cls is news_agent.CategoryAssessment:
            assert "Recent headlines" in prompt
            score = 150 if "earnings headline" in prompt else 10
            return model_cls(score=score, confidence=0.6, headline="h", rationale="r", key_events=["e"])
        assert "SPY technical picture" in prompt and "+100" in prompt
        assert "Retail Sales m/m [high] – RESULT: actual +0.6% vs forecast 0.3% (above forecast)" in prompt
        assert "8:30 AM ET: CPI m/m [high] – forecast 0.2%" in prompt
        return model_cls(summary="Calm day.", key_takeaways=["a"], watch_today=["b"], risks=["c"])

    monkeypatch.setattr(news_sources, "collect", fake_collect)
    monkeypatch.setattr(llm, "check_ready", fake_ready)
    monkeypatch.setattr(llm, "structured", fake_structured)
    order = []

    async def fake_warm():
        order.append("warm")

    async def market():  # fetched while the news is scored; only needed for the summary
        order.append("market")
        today = datetime.now(news_agent.ET).date()
        return "SPY 600", [
            {"date": (today - timedelta(days=1)).isoformat(), "time_et": "8:30 AM ET", "title": "Retail Sales m/m",
             "importance": "high", "result": {"actual": "+0.6%", "forecast": "0.3%", "vs_forecast": "above"}},
            {"date": today.isoformat(), "time_et": "8:30 AM ET", "title": "CPI m/m", "importance": "high",
             "forecast": "0.2%"}]

    monkeypatch.setattr(llm, "warm_up", fake_warm)
    steps = []
    out = asyncio.run(news_agent.run_scan(market(), lambda s, t, m: steps.append(m)))
    assert order == ["warm", "market"]
    assert set(out["timing"]) >= {"news_s", "scoring_s", "summary_s", "ai_calls"}
    by_key = {c["key"]: c for c in out["categories"]}
    assert [c["key"] for c in out["categories"]] == [c.key for c in CATEGORIES]
    assert by_key["earnings"]["score"] == 100                       # clamped
    assert by_key["policy"]["headline"] == "No recent headlines found"
    assert by_key["policy"]["confidence"] == 0.0
    assert by_key["geopolitics"]["sources"][0]["url"] == "https://e.com/a"
    assert out["summary"] == "Calm day." and steps[-1] == "Daily summary written"


def test_scan_stops_early_when_ollama_missing(monkeypatch):
    async def not_ready():
        raise llm.LLMUnavailable("Ollama model 'x' isn't installed. Run: ollama pull x")

    monkeypatch.setattr(llm, "check_ready", not_ready)
    try:
        asyncio.run(news_agent.run_scan(None))
    except llm.LLMUnavailable as exc:
        assert "ollama pull" in str(exc)
    else:
        raise AssertionError("expected LLMUnavailable")


def test_late_news_is_scored_with_one_call(monkeypatch):
    import asyncio

    from backend import llm, news_agent

    calls = []

    async def fake(system, prompt, cls):
        calls.append(prompt)
        return news_agent.LateNewsAssessment(headline="War announced", categories=[
            news_agent.LateCategory(key="geopolitics", score=-85, confidence=0.9),
            news_agent.LateCategory(key="made_up", score=50, confidence=0.9)])

    monkeypatch.setattr(llm, "structured", fake)
    rec = {"target_date": "2026-12-15", "scanned_at": "2026-12-15T08:45:00-05:00",
           "categories": [{"key": "geopolitics", "score": 5, "headline": "quiet"}],
           "later_news": [{"category": "geopolitics", "title": "US announces strikes", "source": "Reuters",
                           "published": "2026-12-15T12:00:00-05:00"}]}
    out = asyncio.run(news_agent.score_late_news(rec))
    assert len(calls) == 1 and "US announces strikes" in calls[0] and "Morning score: +5" in calls[0]
    assert out["status"] == "scored" and out["score"] == -85 and [c["key"] for c in out["categories"]] == ["geopolitics"]
    assert asyncio.run(news_agent.score_late_news({**rec, "later_news": []}))["status"] == "none"


def _incremental_setup(monkeypatch, fresh_for=()):
    """Every category has an old headline; the categories in `fresh_for` also have one from after the
    last scan. Returns the list of categories the AI was asked about and their prompts."""
    now = datetime.now(timezone.utc)
    asked = {}

    def fake_collect(cat):
        items = [{"title": f"{cat.key} old story", "source": "Reuters", "url": "https://e.com/o",
                  "published": now - timedelta(hours=3), "summary": ""}]
        if cat.key in fresh_for:
            items.insert(0, {"title": f"{cat.key} breaking story", "source": "Reuters", "url": "https://e.com/n",
                             "published": now - timedelta(minutes=5), "summary": ""})
        return items, []

    async def fake_ready():
        return None

    async def fake_warm():
        return None

    async def fake_structured(system, prompt, model_cls, retries=2):
        if model_cls is news_agent.CategoryAssessment:
            key = next(c.key for c in CATEGORIES if f"Category: {c.name}\n" in prompt)
            asked[key] = prompt
            return model_cls(score=40, confidence=0.7, headline="updated", rationale="new", key_events=["e"])
        return model_cls(summary="s", key_takeaways=["a"], watch_today=["b"], risks=["c"])

    monkeypatch.setattr(news_sources, "collect", fake_collect)
    monkeypatch.setattr(llm, "check_ready", fake_ready)
    monkeypatch.setattr(llm, "warm_up", fake_warm)
    monkeypatch.setattr(llm, "structured", fake_structured)
    return asked


def _prev_brief(minutes_ago=60):
    at = datetime.now(news_agent.ET) - timedelta(minutes=minutes_ago)
    return {"generated_at": at.isoformat(), "categories": [
        {"key": c.key, "name": c.name, "score": 25, "confidence": 0.6, "headline": f"{c.key} earlier",
         "rationale": "earlier read", "key_events": [], "mode": "always",
         "sources": [{"title": f"{c.key} old story", "url": "https://e.com/o", "published": None}]}
        for c in CATEGORIES]}


async def _context():
    return "SPY 600", []


def test_a_later_scan_only_asks_the_ai_about_categories_with_new_headlines(monkeypatch):
    asked = _incremental_setup(monkeypatch, fresh_for=("geopolitics",))
    prev = _prev_brief()
    steps = []
    out = asyncio.run(news_agent.run_scan(_context(), lambda s, t, m: steps.append(m), None, prev))
    assert list(asked) == ["geopolitics"]                                  # one AI call instead of eight
    p = asked["geopolitics"]
    assert "[NEW] geopolitics breaking story" in p and "was scored +25" in p and "[NEW] geopolitics old" not in p
    by = {c["key"]: c for c in out["categories"]}
    assert by["geopolitics"]["score"] == 40 and by["geopolitics"]["new_headlines"] == 1
    assert by["inflation"]["carried"] and by["inflation"]["score"] == 25
    assert by["inflation"]["carried_from"] == prev["generated_at"]
    assert out["incremental"]["rescored"] == ["geopolitics"] and len(out["incremental"]["carried"]) == len(CATEGORIES) - 1
    assert any(m.startswith("No new news, kept:") for m in steps)


def test_without_a_previous_scan_everything_is_scored(monkeypatch):
    asked = _incremental_setup(monkeypatch)
    out = asyncio.run(news_agent.run_scan(_context(), None, None, None))
    assert len(asked) == len(CATEGORIES) and out["incremental"] is None


def test_which_scans_can_be_built_on():
    from datetime import datetime as dt
    ET = news_agent.ET
    now = dt(2026, 12, 18, 11, 0, tzinfo=ET)
    brief = lambda at: {"generated_at": at.isoformat(), "categories": [{"key": "x"}]}  # noqa: E731
    assert news_agent.build_on(brief(dt(2026, 12, 18, 10, 0, tzinfo=ET)), now)       # earlier today
    assert not news_agent.build_on(brief(dt(2026, 12, 17, 15, 0, tzinfo=ET)), now)   # yesterday: read everything
    assert not news_agent.build_on(brief(dt(2026, 12, 18, 2, 0, tzinfo=ET)), now)    # overnight, before pre-market
    assert not news_agent.build_on({**brief(dt(2026, 12, 18, 10, 0, tzinfo=ET)), "demo": True}, now)
    assert not news_agent.build_on(None, now)


def test_a_release_that_came_out_since_the_last_scan_is_rescored():
    from datetime import datetime as dt
    ET = news_agent.ET
    plan = {"events": [{"date": "2026-12-18", "time_et": "8:30 AM ET", "title": "CPI m/m"}]}
    assert news_agent._release_since(plan, dt(2026, 12, 18, 8, 0, tzinfo=ET), dt(2026, 12, 18, 9, 0, tzinfo=ET))
    assert not news_agent._release_since(plan, dt(2026, 12, 18, 9, 0, tzinfo=ET), dt(2026, 12, 18, 10, 0, tzinfo=ET))
    assert news_agent._can_carry({"mode": "quiet", "headline": "Quiet"}, "off_day")
    assert not news_agent._can_carry({"mode": "off_day", "headline": "x"}, "release")    # plan changed
    assert not news_agent._can_carry({"mode": "always", "headline": "Scoring failed"}, "always")
