"""The morning scan: research every catalyst category online, then score and summarize the day.

Pipeline
  1. One web-research call per category, run in parallel (Claude + web search).
  2. One scoring call that reads all findings, the SPY technical picture and today's
     calendar, and returns validated JSON: per-category scores, the AI daily summary,
     and what to watch.
  3. Code (not the model) combines the scores into the news composite and overall day score.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from . import claude_client
from .categories import CATEGORIES, Category

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")

SCORING_RUBRIC = """Score scale (-100 to +100) for each category = the expected impact on SPY TODAY / this week.
Score the MARKET IMPACT, not whether the news is "good" in a moral sense.
  -100 to -80  Extreme negative shock: new major war or major escalation, financial-system crisis,
               CPI far hotter than expected forcing a hawkish Fed repricing, emergency rate hike.
  -79 to -50   Major negative: hot inflation print, mega-cap earnings disaster dragging the index,
               hawkish Fed surprise, serious tariff escalation, government default risk.
  -49 to -20   Moderately negative: mild data misses, cautious guidance, rising yields, sector weakness.
  -19 to +19   Little or mixed impact, or nothing material new. MOST quiet days belong here.
  +20 to +49   Moderately positive: solid data, decent earnings, easing yields, constructive Fed talk.
  +50 to +79   Major positive: cooler-than-expected CPI, mega-cap blowout earnings with strong guidance,
               dovish Fed pivot, major trade deal.
  +80 to +100  Extreme positive: a major war ends, surprise large rate cut, historic policy relief.
Rules:
  - Reserve |score| >= 50 for news that will genuinely move the whole index, not one stock.
  - Already-priced-in or stale news (older than ~3 days with no new development) scores near 0.
  - Results versus CONSENSUS matter more than the absolute number.
  - confidence (0.0-1.0) = how sure you are of the direction and that the news is real, current
    and material. Use low confidence when sources were thin or conflicting."""


class CategoryAssessment(BaseModel):
    key: str = Field(description="category key exactly as given")
    score: int = Field(description="-100 (extremely bearish for SPY) to 100 (extremely bullish)")
    confidence: float = Field(description="0.0 to 1.0")
    headline: str = Field(description="one-line summary of the most important development")
    rationale: str = Field(description="2-4 sentences explaining the score and expected market impact")
    key_events: list[str] = Field(description="up to 5 short bullet points of specific developments")


class DailyBrief(BaseModel):
    summary: str = Field(description="3-5 short paragraphs: the AI daily briefing for a SPY options trader")
    key_takeaways: list[str] = Field(description="3-6 crisp bullets a trader should know before the open")
    watch_today: list[str] = Field(description="specific times/events/levels to watch during today's session")
    risks: list[str] = Field(description="the main upside and downside risks to the day's bias")
    categories: list[CategoryAssessment]


SYSTEM_RESEARCH = (
    "You are a market-news research agent for a trader who trades only SPY (S&P 500 ETF) options. "
    "Use web search to find the most recent, credible developments. Prefer primary and major "
    "financial sources (Reuters, Bloomberg, AP, WSJ, CNBC, FT, BLS, Federal Reserve, company IR). "
    "Note the publication date of every item and ignore stale news. Report facts, numbers versus "
    "consensus, and the likely direction of impact on SPY. Be concise: at most ~350 words."
)

SYSTEM_SCORING = (
    "You are the chief market strategist for a SPY options trading desk. You turn research notes "
    "into calibrated scores and a clear pre-market briefing. You are disciplined: you do not "
    "exaggerate, and you reserve extreme scores for genuinely index-moving events.\n\n" + SCORING_RUBRIC
)


def _research_prompt(cat: Category, now: datetime) -> str:
    return (
        f"Current date/time: {now:%A, %B %d, %Y %I:%M %p} ET.\n"
        f"Category: {cat.name}\n"
        f"Look for: {cat.focus}.\n\n"
        "Find what happened in the last 24-72 hours and what is scheduled for today and the next few "
        "trading days. For each item give: what happened, when, actual vs expected (if data), and the "
        "likely effect on SPY (bullish / bearish / neutral) and how big. If nothing material happened, "
        "say so plainly."
    )


async def _research_one(cat: Category, now: datetime, sem: asyncio.Semaphore) -> tuple[Category, claude_client.ResearchResult]:
    async with sem:
        try:
            res = await claude_client.research(SYSTEM_RESEARCH, _research_prompt(cat, now))
        except Exception as exc:
            log.exception("research failed for %s", cat.key)
            res = claude_client.ResearchResult(text=f"(research failed: {exc})", sources=[])
        return cat, res


async def run_scan(technical_summary: str, todays_events: list[dict], progress=None) -> dict:
    """Run the full scan. `progress(step, total, message)` is called as work completes."""
    now = datetime.now(ET)
    sem = asyncio.Semaphore(4)
    total = len(CATEGORIES) + 1
    done = 0
    results: dict[str, claude_client.ResearchResult] = {}

    tasks = [asyncio.create_task(_research_one(c, now, sem)) for c in CATEGORIES]
    for fut in asyncio.as_completed(tasks):
        cat, res = await fut
        results[cat.key] = res
        done += 1
        if progress:
            progress(done, total, f"Researched: {cat.name}")

    notes = "\n\n".join(
        f"### {c.name} (key: {c.key})\n{results[c.key].text or '(no findings)'}" for c in CATEGORIES
    )
    events_txt = "\n".join(
        f"- {e.get('time_et') or 'TBD'}: {e['title']} [{e.get('importance', '')}]" for e in todays_events
    ) or "- No scheduled high-impact events found for today."
    prompt = (
        f"Today is {now:%A, %B %d, %Y}, {now:%I:%M %p} ET.\n\n"
        f"## Research notes by category\n{notes}\n\n"
        f"## Today's scheduled events\n{events_txt}\n\n"
        f"## SPY technical picture (computed from price data)\n{technical_summary}\n\n"
        "Score EVERY category listed above (use the exact keys) and write the daily briefing. "
        "The summary should open with the single most important thing for today's SPY session, "
        "then cover the overall tone, the key catalysts and the scheduled events, and say whether "
        "the price action confirms or contradicts the news. Write for a trader, in plain language."
    )
    if progress:
        progress(done, total, "Scoring categories and writing the daily summary")
    brief = await claude_client.structured(SYSTEM_SCORING, prompt, DailyBrief)

    by_key = {a.key: a for a in brief.categories}
    categories_out = []
    for c in CATEGORIES:
        a = by_key.get(c.key)
        categories_out.append({
            "key": c.key,
            "name": c.name,
            "score": max(-100, min(100, a.score)) if a else 0,
            "confidence": max(0.0, min(1.0, a.confidence)) if a else 0.0,
            "headline": a.headline if a else "Not scored",
            "rationale": a.rationale if a else "",
            "key_events": a.key_events[:5] if a else [],
            "sources": results[c.key].sources[:8],
        })
    if progress:
        progress(total, total, "Done")
    return {
        "generated_at": now.isoformat(),
        "summary": brief.summary,
        "key_takeaways": brief.key_takeaways,
        "watch_today": brief.watch_today,
        "risks": brief.risks,
        "categories": categories_out,
    }
