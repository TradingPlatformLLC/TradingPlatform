"""Details shown when a calendar event is clicked: what it is, why it matters for SPY, and links."""

from __future__ import annotations

import re
import urllib.parse
from datetime import date

COMPANIES = {
    "AAPL": "Apple", "MSFT": "Microsoft", "NVDA": "Nvidia", "AMZN": "Amazon", "GOOGL": "Alphabet",
    "META": "Meta", "AVGO": "Broadcom", "TSLA": "Tesla", "BRK-B": "Berkshire Hathaway",
    "JPM": "JPMorgan", "LLY": "Eli Lilly", "V": "Visa", "WMT": "Walmart", "COST": "Costco",
    "ORCL": "Oracle", "NFLX": "Netflix",
}

# (keywords in the title, about text, links, news category key used to find related headlines)
_RULES: list[tuple[tuple[str, ...], str, list[tuple[str, str]], str]] = [
    (("cpi", "consumer price"),
     "The Consumer Price Index measures inflation in what households pay. A hotter-than-expected "
     "reading (especially core CPI) raises the odds of tighter Fed policy and usually hits SPY hard; "
     "a cooler reading is usually bullish. Released at 8:30 AM ET, before the open, so SPY often "
     "gaps on it. One of the biggest scheduled volatility events of the month.",
     [("BLS – CPI data", "https://www.bls.gov/cpi/"),
      ("BLS – CPI release schedule", "https://www.bls.gov/schedule/news_release/cpi.htm")], "inflation"),
    (("ppi", "producer price"),
     "The Producer Price Index measures prices businesses receive – an early signal for consumer "
     "inflation. It moves SPY less than CPI, but a big surprise can shift rate expectations.",
     [("BLS – PPI data", "https://www.bls.gov/ppi/")], "inflation"),
    (("pce", "personal income", "personal spending"),
     "The PCE price index is the Fed's preferred inflation gauge. Core PCE versus expectations "
     "feeds directly into rate-cut or rate-hike odds.",
     [("BEA – PCE price index", "https://www.bea.gov/data/personal-consumption-expenditures-price-index")],
     "inflation"),
    (("nonfarm", "payroll", "employment situation", "unemployment rate", "jobs report"),
     "The monthly jobs report (nonfarm payrolls and the unemployment rate). Very strong numbers can "
     "push yields up and hurt stocks; very weak numbers raise recession fears. Released 8:30 AM ET, "
     "usually the first Friday of the month – a major volatility event.",
     [("BLS – Employment Situation", "https://www.bls.gov/news.release/empsit.toc.htm"),
      ("BLS – release schedule", "https://www.bls.gov/schedule/news_release/empsit.htm")], "economy"),
    (("jobless claims", "unemployment claims", "initial claims"),
     "Weekly initial jobless claims, every Thursday at 8:30 AM ET. A sudden jump signals a weakening "
     "labor market; usually a small market mover unless the trend breaks.",
     [("Department of Labor – weekly claims", "https://www.dol.gov/ui/data.pdf")], "economy"),
    (("jolts", "job openings"),
     "Job openings and labor turnover. Shows how tight the labor market is; a moderate market mover.",
     [("BLS – JOLTS", "https://www.bls.gov/jlt/")], "economy"),
    (("gdp",),
     "Gross domestic product – the broadest measure of economic growth. Big surprises shift recession "
     "and rate expectations.",
     [("BEA – GDP", "https://www.bea.gov/data/gdp/gross-domestic-product")], "economy"),
    (("retail sales",),
     "Monthly retail sales – a read on consumer spending, about two-thirds of the economy.",
     [("Census Bureau – retail sales", "https://www.census.gov/retail/index.html")], "economy"),
    (("ism", "pmi"),
     "Purchasing managers' survey. Above 50 means expansion, below 50 contraction. The prices-paid "
     "component is watched as an inflation signal.",
     [("ISM Report On Business", "https://www.ismworld.org/supply-management-news-and-reports/reports/ism-report-on-business/")],
     "economy"),
    (("sentiment", "michigan", "consumer confidence"),
     "Consumer sentiment survey, including inflation expectations that the Fed watches.",
     [("University of Michigan surveys", "https://www.sca.isr.umich.edu/")], "economy"),
    (("philly fed", "philadelphia fed", "empire state", "richmond fed", "kansas city fed", "dallas fed",
      "manufacturing index"),
     "A regional Federal Reserve bank's monthly survey of manufacturers (the Philly Fed, Empire State, "
     "Richmond, Kansas City and Dallas surveys). It's economic data, not Fed policy: above 0 means more "
     "factories report growth than decline. An early read on the national ISM survey; it moves SPY a "
     "little, more when it surprises by a lot.",
     [("Philadelphia Fed – Manufacturing Business Outlook Survey",
       "https://www.philadelphiafed.org/surveys-and-data/regional-economic-analysis/manufacturing-business-outlook-survey")],
     "economy"),
    (("fomc", "fed", "federal funds", "powell", "fed chair", "rate decision"),
     "Federal Reserve policy. A rate decision is released at 2:00 PM ET with the press conference at "
     "2:30 PM ET – SPY often swings in both directions that afternoon. Speeches and minutes move the "
     "market when they change expectations for future rate cuts or hikes.",
     [("Federal Reserve – FOMC calendar", "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"),
      ("Federal Reserve – press releases", "https://www.federalreserve.gov/newsevents/pressreleases.htm"),
      ("CME FedWatch – rate odds", "https://www.cmegroup.com/markets/interest-rates/cme-fedwatch-tool.html")],
     "fed_rates"),
    (("quad witching", "options expiration", "opex"),
     "Options expiration. A large amount of SPY options open interest expires, which can pin SPY "
     "near big strikes during the day and release that pin afterwards. Quarterly (quad witching) "
     "expirations also include index rebalances at the close and bring heavy volume.",
     [("SPY options chain (Yahoo Finance)", "https://finance.yahoo.com/quote/SPY/options/")], "sentiment"),
    (("market closed", "early close", "holiday"),
     "US stock market holiday schedule. On early-close days the market shuts at 1:00 PM ET and "
     "volume is usually light.",
     [("NYSE – holidays and trading hours", "https://www.nyse.com/markets/hours-calendars")], ""),
]


def _news_search(title: str, d: str) -> str:
    try:
        month = date.fromisoformat(d).strftime("%B %Y")
    except ValueError:
        month = ""
    q = urllib.parse.quote(f"{title} {month}".strip(), safe="")
    return f"https://news.google.com/search?q={q}&hl=en-US&gl=US&ceid=US:en"


def enrich(event: dict) -> dict:
    """Return a copy of the event with `about`, `links` and `match_terms` filled in."""
    e = dict(event)
    title = e.get("title", "")
    low = title.lower()
    about, links, news_key, terms = "", [], "", []

    if e.get("category") == "earnings":
        m = re.match(r"^([A-Z.\-]+) earnings", title)
        sym = m.group(1) if m else ""
        name = COMPANIES.get(sym, sym) or "Company"
        about = (f"{name} quarterly earnings. Results and especially guidance versus expectations can "
                 "move the stock sharply after the report"
                 + (", and as one of the largest S&P 500 weights it can move SPY itself – watch the "
                    "after-hours reaction and the next morning's gap." if e.get("importance") == "high"
                    else "; the effect on SPY is usually modest unless it changes the outlook for its sector."))
        if sym:
            links = [(f"{sym} quote and news (Yahoo Finance)", f"https://finance.yahoo.com/quote/{sym}/"),
                     (f"{sym} earnings history (Yahoo Finance)",
                      f"https://finance.yahoo.com/calendar/earnings?symbol={sym}")]
        news_key, terms = "earnings", [t for t in (sym, name) if t]
    else:
        for words, text, rule_links, key in _RULES:
            if any(re.search(rf"\b{re.escape(w)}\b", low) for w in words):
                about, links, news_key = text, list(rule_links), key
                terms = [w for w in words if len(w) > 2]
                break
    if not about:
        about = "A scheduled event that can affect market sentiment. Check the news link for details."

    if e.get("source") == "econ-feed":
        links.append(("Forex Factory economic calendar", "https://www.forexfactory.com/calendar"))
    links.append(("Latest news about this event (Google News)", _news_search(title, e.get("date", ""))))
    e.update(about=about, links=[{"title": t, "url": u} for t, u in links],
             news_category=news_key, match_terms=terms)
    return e
