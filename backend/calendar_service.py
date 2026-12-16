"""Calendar of market-moving dates: computed dates plus an AI agent that finds data releases and earnings."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from . import claude_client, storage
from .config import settings
from .market_calendar import computed_events

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")


class CalendarEvent(BaseModel):
    date: str = Field(description="YYYY-MM-DD")
    time_et: str = Field(description="e.g. '8:30 AM ET', 'After close', 'Before open', or '' if unknown")
    title: str
    category: Literal["inflation", "fed", "economy", "earnings", "policy", "geopolitics", "other"]
    importance: Literal["high", "medium", "low"]
    notes: str = Field(description="consensus/forecast and previous value if known, or why it matters")


class CalendarList(BaseModel):
    events: list[CalendarEvent]


SYSTEM = (
    "You build an economic and earnings calendar for a trader who trades only SPY options. "
    "Use web search to find officially scheduled dates. Only include dates you found in a source; "
    "never guess. Times are US/Eastern."
)


async def fetch_ai_events(days: int = 45) -> list[dict]:
    today = datetime.now(ET).date()
    end = today + timedelta(days=days)
    research = await claude_client.research(
        SYSTEM,
        f"Today is {today:%A, %B %d, %Y}. List the scheduled market-moving events from {today} to {end}:\n"
        "- CPI, core CPI, PPI, PCE (BLS / BEA release schedules) with consensus if available\n"
        "- Jobs report (nonfarm payrolls), weekly jobless claims (just note Thursdays), JOLTS, GDP, "
        "retail sales, ISM PMIs, consumer sentiment\n"
        "- FOMC meetings, FOMC minutes, Fed chair testimony/speeches, Jackson Hole if in range\n"
        "- Earnings dates for the largest S&P 500 companies (Apple, Microsoft, Nvidia, Amazon, Alphabet, "
        "Meta, Broadcom, Tesla, JPMorgan, Berkshire, Eli Lilly, Walmart, Costco, Oracle, Netflix) and "
        "bellwethers, with before-open/after-close timing\n"
        "- Treasury refunding, debt ceiling / shutdown deadlines, major elections or summits\n"
        "Give the date, time, and consensus/previous values where known.",
        max_searches=10,
    )
    result = await claude_client.structured(
        SYSTEM,
        f"Today is {today}. Convert these research notes into calendar events between {today} and {end}. "
        "Mark CPI, PCE, jobs report, FOMC and mega-cap earnings (top 10 S&P weights) as high importance. "
        "Skip anything without a concrete date.\n\n" + research.text,
        CalendarList,
        effort="medium",
    )
    return [{**e.model_dump(), "source": "ai"} for e in result.events]


def _dedupe(events: list[dict]) -> list[dict]:
    seen, out = set(), []
    for e in sorted(events, key=lambda e: (e["date"], e.get("source") != "computed")):
        key = (e["date"], e["title"].lower()[:28])
        if key not in seen:
            seen.add(key)
            out.append(e)
    return out


async def refresh(days: int = 45) -> dict:
    ai_events = await fetch_ai_events(days)
    payload = {"updated_at": datetime.now(ET).isoformat(), "ai_events": ai_events}
    storage.save("calendar", payload)
    return payload


def get_events(days: int = 45, start: date | None = None) -> list[dict]:
    start = start or datetime.now(ET).date()
    end = start + timedelta(days=days)
    if settings.demo_mode:
        from .demo_data import sample_ai_events

        source = sample_ai_events()
    else:
        source = (storage.load("calendar") or {}).get("ai_events", [])
    ai = [e for e in source if start.isoformat() <= e["date"] <= end.isoformat()]
    return _dedupe(computed_events(start, end) + ai)


def events_on(d: date) -> list[dict]:
    return [e for e in get_events(0, d) if e["date"] == d.isoformat()]
