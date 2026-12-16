"""Exercise the scan pipeline with the Claude calls stubbed out (no network)."""
import asyncio

from backend import claude_client, news_agent
from backend.categories import CATEGORIES


def test_run_scan_pipeline(monkeypatch):
    async def fake_research(system, prompt, max_searches=6, effort="medium"):
        return claude_client.ResearchResult(text="Nothing material.", sources=[{"title": "x", "url": "https://e.com"}])

    async def fake_structured(system, prompt, model_cls, effort="high"):
        assert "SPY technical picture" in prompt
        return news_agent.DailyBrief(
            summary="Calm day.", key_takeaways=["a"], watch_today=["b"], risks=["c"],
            categories=[news_agent.CategoryAssessment(key=c.key, score=150 if c.key == "earnings" else 0,
                                                      confidence=0.5, headline="h", rationale="r", key_events=[])
                        for c in CATEGORIES if c.key != "policy"],
        )

    monkeypatch.setattr(claude_client, "research", fake_research)
    monkeypatch.setattr(claude_client, "structured", fake_structured)
    steps = []
    out = asyncio.run(news_agent.run_scan("SPY 600", [], lambda s, t, m: steps.append(m)))
    by_key = {c["key"]: c for c in out["categories"]}
    assert len(out["categories"]) == len(CATEGORIES)
    assert by_key["earnings"]["score"] == 100          # clamped
    assert by_key["policy"]["headline"] == "Not scored"  # missing category handled
    assert by_key["geopolitics"]["sources"][0]["url"] == "https://e.com"
    assert steps[-1] == "Done"
