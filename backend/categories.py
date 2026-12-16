"""The catalyst categories the news agent scans, and how much each one moves SPY.

`weight` is the base importance of the category in the news composite. The agent's
per-category `confidence` and `impact` further scale it, so a quiet category with
nothing new barely moves the composite while a major shock dominates it.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Category:
    key: str
    name: str
    weight: float
    focus: str  # what the research agent should look for


CATEGORIES: list[Category] = [
    Category(
        key="geopolitics",
        name="Global & Geopolitical News",
        weight=1.2,
        focus=(
            "wars, ceasefires, peace deals, military escalation, sanctions, terrorism, "
            "elections and government collapses, tariffs and trade wars, major policy shifts in "
            "China, Europe, Middle East, Russia/Ukraine, Taiwan; oil supply shocks"
        ),
    ),
    Category(
        key="fed_rates",
        name="Federal Reserve & Interest Rates",
        weight=1.3,
        focus=(
            "FOMC decisions and minutes, Fed chair and governor speeches, rate cut/hike "
            "probabilities (CME FedWatch), Treasury yields (2y/10y), dollar strength, "
            "bond auctions, balance sheet / QT changes"
        ),
    ),
    Category(
        key="inflation",
        name="Inflation (CPI / PPI / PCE)",
        weight=1.3,
        focus=(
            "CPI, core CPI, PPI, PCE and core PCE releases versus consensus estimates, "
            "inflation expectations, wage growth, energy and shelter prices"
        ),
    ),
    Category(
        key="economy",
        name="Economic Data & Labor",
        weight=1.0,
        focus=(
            "nonfarm payrolls, unemployment rate, jobless claims, JOLTS, GDP, retail sales, "
            "ISM manufacturing/services PMI, consumer sentiment, housing data, recession signals"
        ),
    ),
    Category(
        key="earnings",
        name="Mega-Cap Earnings & Guidance",
        weight=1.2,
        focus=(
            "earnings and guidance from the largest SPY weights (Apple, Microsoft, Nvidia, "
            "Amazon, Alphabet, Meta, Broadcom, Tesla, Berkshire, JPMorgan, Eli Lilly, etc.) "
            "and bellwethers; beats/misses, after-hours moves, AI capex commentary"
        ),
    ),
    Category(
        key="corporate",
        name="Big-Name Corporate & Sector News",
        weight=0.8,
        focus=(
            "major M&A, antitrust rulings, product launches, layoffs, bank stress, "
            "credit events, semiconductor export controls, sector rotation, big analyst calls"
        ),
    ),
    Category(
        key="policy",
        name="Fiscal Policy & Government",
        weight=0.8,
        focus=(
            "government shutdown risk, debt ceiling, tax legislation, stimulus or spending "
            "bills, regulatory actions, executive orders affecting markets"
        ),
    ),
    Category(
        key="sentiment",
        name="Market Sentiment & Positioning",
        weight=0.7,
        focus=(
            "overnight futures (ES), VIX level and term structure, global markets overnight "
            "(Asia/Europe), fund flows, options positioning / gamma exposure, OPEX effects, "
            "put/call ratio, notable market-wide technical breakdowns or breakouts"
        ),
    ),
]

CATEGORY_BY_KEY = {c.key: c for c in CATEGORIES}
