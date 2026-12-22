"""Dates that can be computed without the internet: NYSE holidays, monthly OPEX, quad witching, FOMC."""

from __future__ import annotations

from datetime import date, timedelta

# Published FOMC meeting schedule (decision is announced on the second day at 2:00 PM ET).
# Add future years here as the Fed publishes them; the calendar agent also finds them online.
FOMC_DECISION_DAYS = {
    2026: ["2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17",
           "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09"],
    # The Fed's revised tentative schedule of November 12, 2026: October 26-27 is a strategy meeting
    # without a rate decision, and the last decision of the year moved from December to November.
    2027: ["2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09",
           "2027-07-28", "2027-09-15", "2027-11-17"],
}


def _easter(year: int) -> date:
    """Anonymous Gregorian algorithm."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    d = date(year, month, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    d = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def _observed(d: date, allow_friday: bool = True) -> date | None:
    if d.weekday() == 5:
        return d - timedelta(days=1) if allow_friday else None
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def nyse_holidays(year: int) -> dict[date, str]:
    hol: dict[date, str] = {}

    def add(d: date | None, name: str) -> None:
        if d:
            hol[d] = name

    # NYSE does not close on Friday Dec 31 when New Year's Day falls on a Saturday.
    add(_observed(date(year, 1, 1), allow_friday=False), "New Year's Day")
    add(_nth_weekday(year, 1, 0, 3), "Martin Luther King Jr. Day")
    add(_nth_weekday(year, 2, 0, 3), "Presidents' Day")
    add(_easter(year) - timedelta(days=2), "Good Friday")
    add(_last_weekday(year, 5, 0), "Memorial Day")
    add(_observed(date(year, 6, 19)), "Juneteenth")
    add(_observed(date(year, 7, 4)), "Independence Day")
    add(_nth_weekday(year, 9, 0, 1), "Labor Day")
    add(_nth_weekday(year, 11, 3, 4), "Thanksgiving Day")
    add(_observed(date(year, 12, 25)), "Christmas Day")
    return hol


def is_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d not in nyse_holidays(d.year)


PREMARKET_OPEN = (4, 0)      # pre-market trading starts 4:00 AM ET
REGULAR_CLOSE = (16, 0)
EARLY_CLOSE = (13, 0)        # 1:00 PM ET on the NYSE's half days


def early_close(d: date) -> bool:
    """The NYSE's 1:00 PM half days: July 3, the day after Thanksgiving, Christmas Eve (when trading)."""
    if not is_trading_day(d):
        return False
    return d == date(d.year, 7, 3) or d == _nth_weekday(d.year, 11, 3, 4) + timedelta(days=1) \
        or d == date(d.year, 12, 24)


def market_close(d: date) -> tuple[int, int]:
    """The regular session's closing time (hour, minute) in New York on a trading day."""
    return EARLY_CLOSE if early_close(d) else REGULAR_CLOSE


def monthly_opex(year: int, month: int) -> date:
    """Standard monthly options expiration: third Friday, or Thursday if Friday is a holiday."""
    d = _nth_weekday(year, month, 4, 3)
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d


def computed_events(start: date, end: date) -> list[dict]:
    events: list[dict] = []
    for year in range(start.year, end.year + 1):
        for d, name in nyse_holidays(year).items():
            events.append(_ev(d, f"Market closed – {name}", "holiday", "high", "NYSE/Nasdaq closed."))
        # Early closes (1:00 PM ET)
        thanksgiving = _nth_weekday(year, 11, 3, 4)
        events.append(_ev(thanksgiving + timedelta(days=1), "Early close 1:00 PM ET (day after Thanksgiving)",
                          "holiday", "medium", "Low volume session."))
        xmas_eve = date(year, 12, 24)
        if is_trading_day(xmas_eve):
            events.append(_ev(xmas_eve, "Early close 1:00 PM ET (Christmas Eve)", "holiday", "medium",
                              "Low volume session."))
        july3 = date(year, 7, 3)
        if early_close(july3):
            events.append(_ev(july3, "Early close 1:00 PM ET (day before Independence Day)", "holiday", "medium",
                              "Low volume session."))
        for month in range(1, 13):
            d = monthly_opex(year, month)
            quad = month in (3, 6, 9, 12)
            events.append(_ev(
                d,
                "Quad witching (quarterly OPEX)" if quad else "Monthly options expiration (OPEX)",
                "opex", "high" if quad else "medium",
                "Large SPY options open interest expires; pinning and volatility around strikes "
                "is common." + (" Index rebalances also hit at the close." if quad else ""),
                "4:00 PM ET",
            ))
        for ds in FOMC_DECISION_DAYS.get(year, []):
            d = date.fromisoformat(ds)
            events.append(_ev(d, "FOMC rate decision + statement", "fed", "high",
                              "Press conference at 2:30 PM ET. Expect elevated volatility.", "2:00 PM ET"))
    return sorted([e for e in events if start.isoformat() <= e["date"] <= end.isoformat()],
                  key=lambda e: e["date"])


def _ev(d: date, title: str, category: str, importance: str, notes: str = "", time_et: str = "") -> dict:
    return {"date": d.isoformat(), "time_et": time_et, "title": title, "category": category,
            "importance": importance, "notes": notes, "source": "computed"}
