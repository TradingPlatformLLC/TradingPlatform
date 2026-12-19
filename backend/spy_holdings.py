"""SPY's 50 biggest holdings with rough weights (% of the fund), for the earnings calendar.

The weights drift every day with prices and the list changes slowly (a few names a year), so these
are approximate: good enough to rank how much a company's report can move SPY. Alphabet's two share
classes are counted together under GOOGL. Update now and then from SPDR's holdings page.
"""

TOP_HOLDINGS: dict[str, tuple[str, float]] = {
    "NVDA": ("Nvidia", 7.0), "MSFT": ("Microsoft", 6.5), "AAPL": ("Apple", 6.5), "AMZN": ("Amazon", 4.0),
    "GOOGL": ("Alphabet", 3.8), "META": ("Meta", 3.0), "AVGO": ("Broadcom", 2.5), "TSLA": ("Tesla", 2.0),
    "BRK-B": ("Berkshire Hathaway", 1.7), "JPM": ("JPMorgan Chase", 1.5), "LLY": ("Eli Lilly", 1.3),
    "V": ("Visa", 1.0), "ORCL": ("Oracle", 0.9), "NFLX": ("Netflix", 0.8), "XOM": ("Exxon Mobil", 0.8),
    "MA": ("Mastercard", 0.8), "WMT": ("Walmart", 0.8), "COST": ("Costco", 0.7), "JNJ": ("Johnson & Johnson", 0.7),
    "PLTR": ("Palantir", 0.7), "HD": ("Home Depot", 0.6), "ABBV": ("AbbVie", 0.6), "PG": ("Procter & Gamble", 0.6),
    "BAC": ("Bank of America", 0.6), "AMD": ("AMD", 0.6), "UNH": ("UnitedHealth", 0.5), "CVX": ("Chevron", 0.5),
    "GE": ("GE Aerospace", 0.5), "KO": ("Coca-Cola", 0.5), "CSCO": ("Cisco", 0.5), "IBM": ("IBM", 0.4),
    "WFC": ("Wells Fargo", 0.4), "PM": ("Philip Morris", 0.4), "MS": ("Morgan Stanley", 0.4),
    "CRM": ("Salesforce", 0.4), "ABT": ("Abbott", 0.4), "GS": ("Goldman Sachs", 0.4), "MU": ("Micron", 0.4),
    "LIN": ("Linde", 0.4), "MCD": ("McDonald's", 0.3), "AXP": ("American Express", 0.3), "INTU": ("Intuit", 0.3),
    "DIS": ("Disney", 0.3), "MRK": ("Merck", 0.3), "T": ("AT&T", 0.3), "NOW": ("ServiceNow", 0.3),
    "RTX": ("RTX", 0.3), "CAT": ("Caterpillar", 0.3), "PEP": ("PepsiCo", 0.3), "UBER": ("Uber", 0.3),
}

HIGH_WEIGHT = 1.5    # about the top 10: a report can move SPY on its own
MEDIUM_WEIGHT = 0.5  # big enough to matter on a quiet day


def importance(weight: float) -> str:
    return "high" if weight >= HIGH_WEIGHT else "medium" if weight >= MEDIUM_WEIGHT else "low"
