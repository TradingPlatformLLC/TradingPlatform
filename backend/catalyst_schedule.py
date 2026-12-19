"""Which news categories have a scheduled catalyst today, so the full scan can treat them differently.

Some catalysts are known in advance: CPI, PPI, PCE, the jobs report, retail sales, FOMC decisions,
the earnings dates of SPY's top 50 holdings. Others (wars, sanctions, a surprise policy move) can happen any time.
Scoring an inflation category every day as if an inflation report had just come out invites the
model to read week-old CPI commentary as news. So the full scan checks the calendar first:

  release   a scheduled release in this category today (or late yesterday, e.g. an FOMC decision at
            2 PM or earnings after the close): scored against its forecast, before or after it's out
  off_day   nothing scheduled: only fresh headlines are read, only genuinely new developments count,
            and a score under OFF_DAY_MIN is treated as quiet (left out of the news score)
  quiet     nothing scheduled and no fresh headlines: no AI call at all
  normal    the calendar isn't current (this week's releases not fetched, earnings dates not checked),
            so the category is scored the usual way rather than risk calling a release day quiet

Categories without scheduled releases (geopolitics, policy, corporate, sentiment) are always scored.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .event_results import _released_at
from .market_calendar import is_trading_day

ET = ZoneInfo("America/New_York")

# news category -> the calendar categories of its scheduled releases
SCHEDULED = {"inflation": ("inflation",), "fed_rates": ("fed",), "economy": ("economy",),
             "earnings": ("earnings",)}
FRESH_HOURS = 18      # an off day only reads headlines from the last 18 hours
OFF_DAY_MIN = 20      # an off-day score smaller than this is treated as quiet (not counted)
LATE_RELEASE = (14, 0)  # yesterday's releases from 2 PM ET on (FOMC, minutes) still matter today
LOOKAHEAD_DAYS = 8    # how far ahead "next scheduled" looks


def previous_trading_day(d: date) -> date:
    d -= timedelta(days=1)
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d


def window_start(now: datetime) -> date:
    """The first date the schedule needs events from (the previous trading day)."""
    return previous_trading_day(now.astimezone(ET).date())


def _major(e: dict) -> bool:
    return e.get("importance") in ("high", "medium")


def _counts_today(e: dict, today: str, prev: str) -> bool:
    if e["date"] == today:
        return True
    if e["date"] != prev:
        return False
    if e.get("category") == "earnings":  # yesterday after the close (or at an unknown time): today reacts;
        return e.get("session") != "before-open"  # yesterday before the open was yesterday's reaction
    t = _released_at(e)
    return (t.hour, t.minute) >= LATE_RELEASE


def build(events: list[dict], cov: dict, now: datetime) -> dict:
    """The plan for each scheduled category. `events` are calendar events (with results attached) from
    the previous trading day on; `cov` is calendar_service.coverage()."""
    now = now.astimezone(ET)
    today = now.date().isoformat()
    prev = previous_trading_day(now.date()).isoformat()
    plans = {}
    for key, cal_cats in SCHEDULED.items():
        mine = sorted((e for e in events if e.get("category") in cal_cats), key=_released_at)
        releases = [e for e in mine if _major(e) and _counts_today(e, today, prev)]
        minor = [e for e in mine if not _major(e) and e["date"] == today]  # e.g. Fed officials' speeches
        upcoming = [e for e in mine if _major(e) and e["date"] > today][:3]
        known = cov.get("earnings_ok") if key == "earnings" else cov.get("econ_ok")
        if releases:
            mode, note = "release", ""
        elif not known:
            mode = "normal"
            note = ("Calendar not current (" + "; ".join(cov.get("problems") or ["not fetched"])
                    + "), so this category was scored as usual.")
        else:
            mode, note = "off_day", ""
        if key == "earnings":
            extra = {"week_note": earnings_week(mine, now)}
        else:
            extra = {}
        plans[key] = {"mode": mode, "note": note, **extra,
                      "events": [_brief(e, now) for e in releases],
                      "minor": [_brief(e, now) for e in minor],
                      "upcoming": [_brief(e, now) for e in upcoming]}
    return {"built_at": now.isoformat(), "categories": plans, "problems": cov.get("problems") or [],
            "econ_through": cov.get("econ_through")}


def earnings_week(events: list[dict], now: datetime) -> str:
    """One line for the AI: which of SPY's top holdings report in the next 7 days, and how much of
    SPY they add up to."""
    today = now.astimezone(ET).date()
    end = (today + timedelta(days=7)).isoformat()
    evs = sorted((e for e in events if e.get("category") == "earnings" and e.get("weight")
                  and today.isoformat() <= e["date"] <= end), key=lambda e: (e["date"], -e["weight"]))
    if not evs:
        return "No top-50 SPY company reports earnings in the next 7 days."
    total = sum(e["weight"] for e in evs)

    def one(e):
        day = "today" if e["date"] == today.isoformat() else f"{date.fromisoformat(e['date']):%a %b %d}"
        when = {"before-open": " before the open", "after-close": " after the close"}.get(e.get("session"), "")
        est = f", EPS est ${e['eps_estimate']:.2f}" if e.get("eps_estimate") is not None else ""
        return f"{e['symbol']} {day}{when} (~{e['weight']:.1f}% of SPY{est})"
    return (f"Earnings in the next 7 days: {len(evs)} of SPY's top 50 holdings, together about {total:.0f}% of SPY: "
            + "; ".join(one(e) for e in evs) + ".")


def _brief(e: dict, now: datetime) -> dict:
    from .event_results import result_text

    return {"date": e["date"], "time_et": e.get("time_et") or "", "title": e["title"],
            "importance": e.get("importance", ""), "forecast": e.get("forecast") or "",
            "previous": e.get("previous") or "", "result": result_text(e.get("result")),
            "released": now >= _released_at(e)}


def event_lines(evs: list[dict], now: datetime) -> str:
    """Prompt lines for scheduled events: when, what, forecast/previous, and the result if known."""
    today = now.astimezone(ET).date().isoformat()
    out = []
    for e in evs:
        day = "today" if e["date"] == today else f"{date.fromisoformat(e['date']):%a %b %d}"
        when = f"{day} {e['time_et']}".strip() if e["time_et"] else f"{day} (time not given)"
        nums = ", ".join(f"{k} {e[k]}" for k in ("forecast", "previous") if e.get(k))
        status = (f"RESULT: {e['result']}" if e["result"]
                  else "already released – find the actual number in the headlines" if e["released"]
                  else "NOT released yet")
        out.append(f"- {e['title']} [{e['importance']}], {when}" + (f" ({nums})" if nums else "") + f" – {status}")
    return "\n".join(out)
