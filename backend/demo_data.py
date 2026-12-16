"""Sample brief and calendar events so the dashboard can be explored without API calls (DEMO_MODE=1)."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .categories import CATEGORIES
from .market_calendar import is_trading_day

ET = ZoneInfo("America/New_York")

_SAMPLE = {
    "geopolitics": (-35, 0.7, "Shipping disruptions in the Red Sea flare up again; oil +2% overnight",
                    "Renewed attacks on commercial shipping push crude higher and revive inflation worries. "
                    "Not a new war, so the impact is moderate rather than extreme."),
    "fed_rates": (15, 0.6, "Fed speakers lean patient; 10-year yield eases to 4.12%",
                  "Two governors signalled no rush to hike, and yields slipped. Mildly supportive for equities."),
    "inflation": (-10, 0.5, "CPI due Thursday; consensus 0.3% m/m core",
                  "No release today. Positioning ahead of CPI tends to keep ranges tight until the print."),
    "economy": (10, 0.5, "Jobless claims steady at 221k; ISM services beat (54.1 vs 52.8)",
                "Data points to a resilient economy without overheating – a mild positive."),
    "earnings": (45, 0.8, "Mega-cap chipmaker beats and raises guidance; shares +6% pre-market",
                 "A top-5 SPY weight beat on revenue and raised data-center guidance, lifting semis and "
                 "Nasdaq futures. Large enough to pull the index higher."),
    "corporate": (5, 0.4, "Large-cap bank merger approved; little index impact",
                  "Notable deal, but sector-specific with minimal SPY effect."),
    "policy": (-5, 0.4, "Funding bill negotiations continue; shutdown deadline in 3 weeks",
               "Headline risk exists but no deadline is imminent."),
    "sentiment": (20, 0.6, "ES futures +0.4%; VIX 15.8; Europe higher",
                  "Risk-on tone overnight with volatility subdued."),
}


def sample_brief() -> dict:
    cats = []
    for c in CATEGORIES:
        score, conf, headline, rationale = _SAMPLE[c.key]
        cats.append({"key": c.key, "name": c.name, "score": score, "confidence": conf, "headline": headline,
                     "rationale": rationale, "key_events": [headline], "sources": []})
    return {
        "generated_at": datetime.now(ET).isoformat(),
        "summary": (
            "**DEMO DATA – run a live scan for real news.**\n\n"
            "The most important driver this morning is mega-cap earnings: a top SPY weight beat and raised "
            "guidance, and index futures are higher with it. Offsetting that, renewed Red Sea shipping "
            "attacks lifted oil, a modest inflation headwind.\n\n"
            "Fed speakers sounded patient and yields eased, which supports the bid. Thursday's CPI is the "
            "next big catalyst; expect ranges to tighten into it. Check the alignment panel to see whether "
            "SPY's chart confirms this mildly positive news read."
        ),
        "key_takeaways": [
            "Earnings strength from a top index weight is the main bullish driver.",
            "Oil spike from shipping disruptions is the main headwind.",
            "CPI Thursday – volatility likely to compress until then.",
        ],
        "watch_today": ["10:00 AM ET ISM Services", "Prior-day high as breakout trigger", "Crude oil price"],
        "risks": ["Upside: semis momentum broadens", "Downside: oil keeps climbing, yields reverse higher"],
        "categories": cats,
        "demo": True,
    }


def sample_ai_events() -> list[dict]:
    today = datetime.now(ET).date()

    def d(n: int) -> str:
        day = today + timedelta(days=n)
        while not is_trading_day(day):
            day += timedelta(days=1)
        return day.isoformat()

    return [
        {"date": d(0), "time_et": "10:00 AM ET", "title": "ISM Services PMI", "category": "economy",
         "importance": "medium", "notes": "Consensus 52.8", "source": "demo"},
        {"date": d(2), "time_et": "8:30 AM ET", "title": "CPI (Consumer Price Index)", "category": "inflation",
         "importance": "high", "notes": "Core consensus 0.3% m/m", "source": "demo"},
        {"date": d(3), "time_et": "8:30 AM ET", "title": "PPI (Producer Price Index)", "category": "inflation",
         "importance": "medium", "notes": "", "source": "demo"},
        {"date": d(6), "time_et": "After close", "title": "Mega-cap tech earnings", "category": "earnings",
         "importance": "high", "notes": "Sample entry", "source": "demo"},
        {"date": d(9), "time_et": "8:30 AM ET", "title": "Nonfarm payrolls (jobs report)", "category": "economy",
         "importance": "high", "notes": "", "source": "demo"},
    ]
