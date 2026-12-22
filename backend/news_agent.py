"""The full scan: collect each category's news, score it with a local Ollama model, then summarize.

Pipeline
  1. Collect recent headlines per category (Google News RSS + Yahoo Finance, see news_sources.py).
  2. One local-model call per category scores it from -100 to 100 against a fixed rubric.
     Small models do much better with one focused category at a time than with everything at once.
  3. One more call writes the daily briefing from the category results, the SPY technical
     picture and today's calendar.
  4. Code (not the model) combines the scores into the news composite and overall day score.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from . import catalyst_schedule, llm, news_sources, scoring
from .categories import CATEGORIES, Category

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")

SCORING_RUBRIC = """Score scale (-100 to +100) = the expected impact on SPY (the S&P 500 ETF) TODAY / this week.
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
  - Old news (more than ~3 days) or news that is already priced in scores near 0.
  - Results versus EXPECTATIONS matter more than the absolute number.
  - Use ONLY the headlines provided. Do not invent events. If the headlines are thin, say so,
    keep the score near 0 and use low confidence.
  - confidence (0.0-1.0) = how sure you are of the direction and that the news is material."""


class CategoryAssessment(BaseModel):
    score: int = Field(description="-100 (extremely bearish for SPY) to 100 (extremely bullish)")
    confidence: float = Field(description="0.0 to 1.0")
    headline: str = Field(description="one-line summary of the most important development")
    rationale: str = Field(description="2-4 sentences explaining the score and expected market impact")
    key_events: list[str] = Field(description="up to 5 short bullet points of specific developments")


class DailySummary(BaseModel):
    summary: str = Field(description="3-5 short paragraphs: the daily briefing for a SPY options trader")
    key_takeaways: list[str] = Field(description="3-6 crisp bullets a trader should know before the open")
    watch_today: list[str] = Field(description="specific times/events/levels to watch during today's session")
    risks: list[str] = Field(description="the main upside and downside risks to the day's bias")


SYSTEM_SCORING = (
    "You are a disciplined market strategist for a trader who trades only SPY options. You read "
    "news headlines and score how they will move the S&P 500. You do not exaggerate, and you "
    "reserve extreme scores for genuinely index-moving events. Reply with JSON only.\n\n" + SCORING_RUBRIC
)
SYSTEM_SUMMARY = (
    "You are the chief strategist for a SPY options desk writing the pre-market briefing. Be concrete "
    "and plain-spoken. Use only the information provided; never invent numbers or events. Reply with JSON only."
)


RELEASE_RULES = """This category has a SCHEDULED release (listed below). Score it around that release:
  - Before it's out: score what's priced in going into it (positioning, expectations, risk of a surprise),
    keep |score| modest and confidence low; the release itself will decide the day.
  - After it's out: score the SURPRISE versus the forecast (consensus). An in-line number scores near 0
    whatever its absolute level; a big miss or beat in a market-moving direction scores high.
  - Take the actual number from the RESULT given or from the headlines; never invent one."""

OFF_DAY_RULES = """This category has NO scheduled release today (its next ones are listed below). Its
headlines are mostly commentary, previews of upcoming releases and rehashes of older data: those score 0.
Score ONLY a genuinely new, unexpected development from the headlines below (an unscheduled Fed
statement, an emergency announcement, a surprise revision, a profit warning from a mega-cap).
If there is none, score 0 with low confidence."""


# ---------------------------------------------------------------- building on the day's last scan
# The day's first full scan reads and scores everything. A later scan the same day only sends the AI
# the categories that have something new since the last scan: new headlines, a scheduled release whose
# time has passed, or a different plan from the calendar. The rest keep the last scan's result
# ("carried"), so an hourly scan with little news takes a fraction of the time.

def build_on(prev: dict | None, now: datetime) -> dict | None:
    """The last scan, if this scan can build on it: from today (New York time), made from pre-market on
    (4:00 AM ET), with real (not sample) results. None = score everything."""
    if not prev or prev.get("demo") or not prev.get("generated_at") or not prev.get("categories"):
        return None
    then = datetime.fromisoformat(prev["generated_at"]).astimezone(ET)
    now = now.astimezone(ET)
    if then.date() != now.date() or then.hour < 4 or then > now:
        return None
    return prev


def _norm(title: str) -> str:
    return " ".join((title or "").lower().split())


def _new_since(items: list[dict], prev: dict, since: datetime) -> list[dict]:
    """Headlines published after the last scan that it hadn't already read."""
    seen = {_norm(x["title"]) for x in prev.get("sources") or []} | {_norm(e) for e in prev.get("key_events") or []}
    return [i for i in items if i.get("published") and i["published"] > since and _norm(i["title"]) not in seen]


def _event_time(e: dict) -> datetime | None:
    import re

    m = re.match(r"(\d{1,2}):(\d{2})\s*([AP]M)", e.get("time_et") or "", re.I)
    if not m or not e.get("date"):
        return None
    h = int(m.group(1)) % 12 + (12 if m.group(3).upper() == "PM" else 0)
    return datetime.fromisoformat(e["date"]).replace(hour=h, minute=int(m.group(2)), tzinfo=ET)


def _release_since(plan: dict | None, since: datetime, now: datetime) -> bool:
    """Did one of this category's scheduled releases come out between the last scan and now? (An event
    without a usable time counts as maybe, so the category is re-scored.)"""
    for e in (plan or {}).get("events") or []:
        t = _event_time(e)
        if t is None or since < t <= now:
            return True
    return False


def _can_carry(prev: dict | None, mode: str) -> bool:
    """Can this category keep its last result? Only with the same plan as then (an off day that was
    left out as quiet counts as the same), and not after a failed or empty scoring."""
    if not prev or prev.get("headline") in ("Scoring failed", "No recent headlines found"):
        return False
    was = prev.get("mode", "always")
    return was == mode or (was == "quiet" and mode == "off_day")


MARKET_NUMBERS_FOR = "sentiment"  # the category that reads the futures / world market numbers (always re-scored)


def _quiet(cat: Category, headline: str, rationale: str, **extra) -> dict:
    """A category with nothing scheduled and nothing new: left out of the news score."""
    return {"key": cat.key, "name": cat.name, "headline": headline, "rationale": rationale, "key_events": [],
            "sources": [], **extra, "score": 0, "confidence": 0.0, "quiet": True, "mode": "quiet"}


def _fresh(items: list[dict], now: datetime) -> list[dict]:
    cutoff = now - timedelta(hours=catalyst_schedule.FRESH_HOURS)
    return [i for i in items if i.get("published") and i["published"] >= cutoff]


async def _plan_for(cat: Category, schedule) -> dict | None:
    """This category's plan from the calendar check, or None if it's always scored the usual way."""
    if schedule is None or cat.key not in catalyst_schedule.SCHEDULED:
        return None
    try:
        return (await schedule)["categories"][cat.key]
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        log.warning("the calendar check for %s failed: %s", cat.key, exc)
        return {"mode": "normal", "note": "The calendar check failed, so this category was scored as usual.",
                "events": [], "minor": [], "upcoming": []}


async def _score_category(cat: Category, now: datetime, sem: asyncio.Semaphore, timing: dict,
                          schedule=None, prev: dict | None = None, since: datetime | None = None) -> dict:
    """Score one category. `schedule` (an awaitable giving catalyst_schedule.build's result) makes
    categories with scheduled releases score release days and off days differently. `prev` is this
    category's result in the day's last scan (made at `since`): with nothing new since then it's kept
    as it was, without an AI call; with new headlines the AI updates it."""
    t0 = time.monotonic()
    market_txt = ""
    if cat.key == MARKET_NUMBERS_FOR:  # the overnight futures / world markets as numbers (world.py)
        from . import positioning, world

        got = await asyncio.gather(asyncio.to_thread(news_sources.collect, cat), asyncio.to_thread(world.fetch),
                                   asyncio.to_thread(positioning.fetch), return_exceptions=True)
        if isinstance(got[0], BaseException):
            raise got[0]
        items, errors = got[0]
        lines = [] if isinstance(got[1], BaseException) else world.summary_lines(got[1])
        lines += [] if isinstance(got[2], BaseException) else positioning.summary_lines(got[2])
        if lines:
            market_txt = ("\n".join(lines) + "\nThese numbers are live market data: trust them over older headlines. "
                          "Futures and overseas markets moving together is a stronger signal than one alone.\n\n")
    else:
        items, errors = await asyncio.to_thread(news_sources.collect, cat)
    timing["news_s"] = max(timing.get("news_s", 0.0), time.monotonic() - t0)
    sources = [{"title": i["title"], "url": i["url"],
                "published": i["published"].isoformat() if i.get("published") else None} for i in items[:8] if i["url"]]
    # When each headline the model read was published, so a prediction can tell news known before
    # the open from news that came out during the session.
    times = sorted((i["published"].isoformat() for i in items if i.get("published")), reverse=True)[:40]
    plan = await _plan_for(cat, schedule)
    mode = plan["mode"] if plan else "always"
    sched = {"mode": mode}
    if plan:
        sched.update(schedule_note=plan["note"], release_events=[e["title"] for e in plan["events"]],
                     next_release=next((f"{e['title']} ({e['date']})" for e in plan["upcoming"]), None))
    calendar_txt = ""
    if mode == "off_day":
        items = _fresh(items, now)
        if not items:
            nxt = f" Next scheduled: {sched['next_release']}." if sched.get("next_release") else ""
            return _quiet(cat, "Quiet: no scheduled release and no fresh news",
                          f"Nothing in this category is scheduled today and no headlines came out in the last "
                          f"{catalyst_schedule.FRESH_HOURS} hours, so it was skipped (no AI call) and left out "
                          f"of the news score.{nxt}", **sched)
        cutoff = now - timedelta(hours=catalyst_schedule.FRESH_HOURS)
        sources = [s for s in sources if s["published"] and datetime.fromisoformat(s["published"]) >= cutoff]
        calendar_txt = (f"{OFF_DAY_RULES}\n"
                        + (f"Minor scheduled items today:\n{catalyst_schedule.event_lines(plan['minor'], now)}\n" if plan["minor"] else "")
                        + (f"Next scheduled releases:\n{catalyst_schedule.event_lines(plan['upcoming'], now)}\n" if plan["upcoming"] else "")
                        + "\n")
    elif mode == "release":
        calendar_txt = (f"{RELEASE_RULES}\nScheduled:\n{catalyst_schedule.event_lines(plan['events'] + plan['minor'], now)}\n\n")
    if plan and plan.get("week_note"):
        calendar_txt += f"SPY's top holdings reporting soon: {plan['week_note']}\n\n"
    new_items: list[dict] = []
    if prev is not None and since is not None:
        new_items = _new_since(items, prev, since)
        if not new_items and not market_txt and not _release_since(plan, since, now) and _can_carry(prev, mode):
            return {**prev, **{k: v for k, v in sched.items() if k != "mode"}, "carried": True, "carried_from": prev.get("carried_from") or since.isoformat(),
                    "new_headlines": 0}
    if not items and not market_txt:
        return {"key": cat.key, "name": cat.name, "score": 0, "confidence": 0.0,
                "headline": "No recent headlines found", "rationale": "No news could be collected for this category"
                + (f" ({len(errors)} sources failed)." if errors else "."), "key_events": [], "sources": [], **sched}
    earlier = ""
    if prev is not None and since is not None and _can_carry(prev, mode) and not prev.get("quiet"):
        fresh = {_norm(i["title"]) for i in new_items}
        items = [{**i, "title": f"[NEW] {i['title']}"} if _norm(i["title"]) in fresh else i for i in items]
        earlier = (f"Earlier today ({since.astimezone(ET):%I:%M %p} ET) this category was scored {prev['score']:+d} "
                   f"(confidence {prev.get('confidence', 0):.1f}): {prev['headline']}. {prev['rationale']}\n"
                   f"Headlines marked [NEW] came out since then. Update the score: keep it close to the earlier one "
                   f"unless the new headlines change the picture.\n\n")
    prompt = (
        f"Current date/time: {now:%A, %B %d, %Y %I:%M %p} ET.\n"
        f"Category: {cat.name}\nWhat matters here: {cat.focus}.\n\n{calendar_txt}{market_txt}{earlier}"
        f"Recent headlines (newest first):\n{news_sources.as_prompt_lines(items) or '- none found'}\n\n"
        "Score this category's impact on SPY for today's session."
    )
    async with sem:
        try:
            a = await llm.structured(SYSTEM_SCORING, prompt, CategoryAssessment)
        except Exception as exc:
            log.exception("scoring failed for %s", cat.key)
            return {"key": cat.key, "name": cat.name, "score": 0, "confidence": 0.0,
                    "headline": "Scoring failed", "rationale": f"The local model failed: {exc}",
                    "key_events": [i["title"] for i in items[:5]], "sources": sources, **sched}
    score = max(-100, min(100, a.score))
    if mode == "off_day" and abs(score) < catalyst_schedule.OFF_DAY_MIN:  # nothing that moves the index
        return _quiet(cat, a.headline, f"{a.rationale} (Off day: nothing scheduled and its {score:+d} is under "
                      f"{catalyst_schedule.OFF_DAY_MIN}, so it's left out of the news score.)",
                      **{**sched, "key_events": a.key_events[:5], "sources": sources, "headline_count": len(items),
                         "published_times": times, "model_score": score,
                         **({"new_headlines": len(new_items)} if prev is not None else {})})
    return {"key": cat.key, "name": cat.name,
            "score": score, "confidence": max(0.0, min(1.0, a.confidence)),
            "headline": a.headline, "rationale": a.rationale, "key_events": a.key_events[:5],
            "sources": sources, "headline_count": len(items), "published_times": times, **sched,
            **({"new_headlines": len(new_items)} if prev is not None else {})}


async def run_scan(context, progress=None, schedule=None, prev: dict | None = None) -> dict:
    """Run the full scan. `context` is an awaitable giving (technical_summary, todays_events); it is
    only needed for the summary at the end, so the caller can gather it while the news is scored.
    `schedule` is an awaitable giving today's catalyst schedule (catalyst_schedule.build), awaited by
    the scheduled categories once their headlines are in (None: every category is scored as usual).
    `progress(step, total, message)` is called as work completes. `prev` is the day's last scan
    (build_on): categories with nothing new since it keep its result without an AI call."""
    from .config import settings

    await llm.check_ready()
    started = time.monotonic()
    llm.reset_stats()
    warm = asyncio.create_task(llm.warm_up())  # load the model while the headlines download
    timing: dict = {}
    now = datetime.now(ET)
    sem = asyncio.Semaphore(settings.ollama_concurrency)
    total = len(CATEGORIES) + 2  # categories, the summary, then saving (done by the caller)
    done = 0
    results: dict[str, dict] = {}

    if progress:
        progress(0, total, "Collecting news and scoring categories")
    sched_task = asyncio.ensure_future(schedule) if schedule is not None else None
    since = datetime.fromisoformat(prev["generated_at"]) if prev else None
    prev_cats = {c["key"]: c for c in (prev or {}).get("categories") or []}
    tasks = [asyncio.create_task(_score_category(c, now, sem, timing, sched_task, prev_cats.get(c.key) if prev else None,
                                                 since)) for c in CATEGORIES]
    try:
        for fut in asyncio.as_completed(tasks):
            r = await fut
            results[r["key"]] = r
            done += 1
            if progress:
                progress(done, total, f"No new news, kept: {r['name']}" if r.get("carried") else f"Scored: {r['name']}")
        await warm
        _check_scored(results.values())
    except BaseException:  # stopped, or failed: stop the AI calls still running, too
        for t in tasks + [warm] + ([sched_task] if sched_task else []):
            t.cancel()
        if asyncio.iscoroutine(context):
            context.close()  # never reached: the charts and calendar part of the scan isn't needed
        raise
    categories_out = [results[c.key] for c in CATEGORIES]
    timing["scoring_s"] = time.monotonic() - started
    technical_summary, todays_events = await context

    cat_txt = "\n\n".join(_summary_block(c) for c in categories_out)
    from .event_results import result_text

    today = now.date().isoformat()

    def ev_line(e):
        when = e.get("time_et") or "TBD"
        if e["date"] != today:
            when = f"{datetime.fromisoformat(e['date']):%a %b %d}, {when}"
        res = result_text(e.get("result"))
        return (f"- {when}: {e['title']} [{e.get('importance', '')}]"
                + (f" – RESULT: {res}" if res else (f" – forecast {e['forecast']}" if e.get("forecast") else "")))
    past = [e for e in todays_events if e["date"] != today and e.get("result")]  # only past events with a result
    events_txt = "\n".join(ev_line(e) for e in past + [e for e in todays_events if e["date"] == today]) \
        or "- No scheduled high-impact events found for today."
    prompt = (
        f"Today is {now:%A, %B %d, %Y}, {now:%I:%M %p} ET.\n\n"
        f"## Category scores and findings\n{cat_txt}\n\n"
        f"## Today's scheduled events and recent results (actual vs forecast)\n{events_txt}\n\n"
        f"## SPY technical picture (computed from price data, three charts)\n{technical_summary}\n\n"
        "Write the daily briefing. Open with the single most important thing for today's SPY session, "
        "then cover the overall tone, the key catalysts and scheduled events (with the actual results of any "
        "that have come out, against the forecast), and say whether SPY's "
        "price action confirms or contradicts the news. Judge that by the learned chart mix's technical "
        "score and the charts with the biggest share for this trader, name the chart levels that matter "
        "for how they trade, and say when the charts disagree with each other (e.g. 1 Day up, 120 Sessions down). Use the volatility "
        "regime and the market's expected move to say whether buying or selling premium fits today and how far "
        "SPY is priced to move."
    )
    if progress:
        progress(done, total, "Writing the daily summary")
    t0 = time.monotonic()
    try:
        s = await llm.structured(SYSTEM_SUMMARY, prompt, DailySummary)
    except Exception:  # the scores are what the day's prediction needs: don't lose them over the write-up
        log.exception("writing the daily summary failed; using the categories' own headlines")
        s = _plain_summary(categories_out)
    timing["summary_s"] = time.monotonic() - t0
    st = llm.stats
    timing.update(ai_calls=st["calls"], ai_s=round(st["seconds"], 1), load_s=round(st["load_seconds"], 1),
                  tokens=st["tokens"], tokens_per_s=round(st["tokens"] / st["gen_seconds"], 1) if st["gen_seconds"] else None)
    timing = {k: round(v, 1) if isinstance(v, float) else v for k, v in timing.items()}
    log.info("scan timing: %s", timing)
    if progress:
        progress(done + 1, total, "Daily summary written")
    return {
        "generated_at": now.isoformat(),
        "model": llm.model_name(),
        "summary": s.summary,
        "key_takeaways": s.key_takeaways,
        "watch_today": s.watch_today,
        "risks": s.risks,
        "categories": categories_out,
        "schedule": _schedule_info(sched_task),
        "timing": timing,
        "incremental": ({"since": prev["generated_at"],
                         "carried": [c["key"] for c in categories_out if c.get("carried")],
                         "rescored": [c["key"] for c in categories_out if not c.get("carried")]} if prev else None),
    }


def _check_scored(categories) -> None:
    """Stop the scan when the AI failed on half or more of the categories it had to score (Ollama
    crashed or ran out of memory): a score built from the rest would look like a quiet day."""
    asked = [c for c in categories if not c.get("quiet") and not c.get("carried")
             and c.get("headline") != "No recent headlines found"]
    failed = [c for c in asked if c.get("headline") == "Scoring failed"]
    if len(failed) >= 2 and len(failed) * 2 >= len(asked):
        raise RuntimeError(f"the AI failed on {len(failed)} of {len(asked)} categories. {failed[0]['rationale']}")


def _plain_summary(categories: list[dict]) -> DailySummary:
    """The briefing without the AI: the strongest categories' headlines."""
    top = sorted((c for c in categories if not c.get("quiet") and c["score"]), key=lambda c: -abs(c["score"]))[:5]
    return DailySummary(
        summary="The AI couldn't write today's summary, so this lists the strongest categories. The scores are complete.",
        key_takeaways=[f"{c['name']} {c['score']:+d}: {c['headline']}" for c in top], watch_today=[], risks=[])


def _summary_block(c: dict) -> str:
    if c.get("quiet"):
        return f"### {c['name']}: quiet (nothing scheduled, nothing new; not counted)\n{c['headline']}"
    tag = f" – scheduled release day: {', '.join(c['release_events'])}" if c.get("mode") == "release" else ""
    return (f"### {c['name']}: score {c['score']:+d} (confidence {c['confidence']:.1f}){tag}\n{c['headline']}\n"
            f"{c['rationale']}\n" + "\n".join(f"- {e}" for e in c["key_events"]))


def _schedule_info(task) -> dict | None:
    """What the calendar check knew, saved with the scan (None when it wasn't used or failed)."""
    if task is None or not task.done() or task.cancelled() or task.exception():
        return None
    r = task.result()
    return {"problems": r.get("problems") or [], "econ_through": r.get("econ_through"),
            "release_days": {k: [e["title"] for e in p["events"]] for k, p in r["categories"].items() if p["events"]}}


# ---------------------------------------------------------------- surprise news (final grade)

class LateCategory(BaseModel):
    key: str = Field(description="the category key exactly as given")
    score: int = Field(description="-100 to 100: impact on SPY of the NEW news only, beyond what the morning scan knew")
    confidence: float = Field(description="0.0 to 1.0")


class LateNewsAssessment(BaseModel):
    categories: list[LateCategory] = Field(description="one entry per category listed")
    headline: str = Field(description="one line: the most market-moving development after the scan, or 'nothing major'")


SYSTEM_LATE = (
    "You are a disciplined market strategist for a SPY options desk. This morning's prediction was made "
    "from the news known then. You now read only the headlines that came out AFTER it and score how much "
    "NEW market-moving information they add. Follow-ups, repeats and commentary on news the morning "
    "already had score near 0; only genuinely new events (a war announced, an emergency Fed move, a "
    "surprise data release) score high. Reply with JSON only.\n\n" + SCORING_RUBRIC
)


async def score_late_news(rec: dict) -> dict:
    """One AI call at the final grade: score the headlines logged after the scan, per category, with the
    same rubric as the full scan. Returns the stored `surprise` record (status scored / none / failed)."""
    now = datetime.now(ET).isoformat()
    later = rec.get("later_news") or []
    by_cat: dict[str, list[dict]] = {}
    for it in later:
        by_cat.setdefault(it["category"], []).append(it)
    if not by_cat:
        return {"status": "none", "score": 0, "scored_at": now, "headlines": 0}
    morning = {c["key"]: c for c in rec.get("categories") or []}
    names = {c.key: c.name for c in CATEGORIES}
    blocks = []
    for key, items in by_cat.items():
        m = morning.get(key) or {}
        lines = "\n".join(f"  - [{datetime.fromisoformat(i['published']).astimezone(ET):%I:%M %p} ET] {i['title']}"
                          + (f" ({i['source']})" if i.get("source") else "") for i in items[-15:])
        blocks.append(f"Category key: {key} ({names.get(key, key)})\n"
                      f"  Morning score: {m.get('score', 0):+.0f}. Morning headline: {m.get('headline', 'n/a')}\n"
                      f"  Headlines after the scan:\n{lines}")
    prompt = (f"Prediction made at {rec.get('scanned_at')} for {rec['target_date']}.\n\n" + "\n\n".join(blocks)
              + "\n\nScore each category listed above (use the exact keys).")
    try:
        a = await llm.structured(SYSTEM_LATE, prompt, LateNewsAssessment)
    except Exception as exc:
        log.exception("scoring the late news failed")
        return {"status": "failed", "score": None, "scored_at": now, "error": f"{type(exc).__name__}: {exc}",
                "headlines": len(later)}
    cats = [{"key": c.key, "score": max(-100, min(100, c.score)), "confidence": max(0.0, min(1.0, c.confidence))}
            for c in a.categories if c.key in by_cat]
    score = scoring.news_composite(cats) if cats else 0.0
    return {"status": "scored", "score": round(score), "headline": a.headline, "categories": cats,
            "scored_at": now, "headlines": len(later)}
