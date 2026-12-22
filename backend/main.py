"""FastAPI app: JSON API for the dashboard plus the static frontend.

Run:  uvicorn backend.main:app --reload   then open http://localhost:8000
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import breadth, day_review, health, news_sources, world, positioning, calendar_service, catalyst_schedule, chat, notify, event_results, forecast, volatility, learning, market_data, news_watch, scoring, storage, user_settings, llm, ai_models
from .config import APP_VERSION, FRONTEND_DIR, settings
from .demo_data import sample_brief, sample_new_forecast, sample_news_watch
from .market_calendar import is_trading_day, market_close
from .market_data import frame_technicals, get_daily, get_daily_now, intraday_chart, latest_quote, settled_daily
from .technicals import analyze, label_for

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("spy-desk")
ET = ZoneInfo("America/New_York")

scan_state: dict = {"running": False, "status": "idle", "step": 0, "total": 0, "message": "", "error": None,
                    "trigger": None, "history_kept_from": None, "started_at": None, "finished_at": None}
calendar_state: dict = {"running": False, "error": None}
quick_state: dict = {"running": False, "step": "", "last_run": None, "prices_at": None, "error": None}
QUICK_TICK_SECONDS = 30  # how often the quick-update timer checks whether one is due
RESULTS_WAIT = 120  # seconds the daily summary waits for event results still being looked up
SCHEDULE_WAIT = 90  # seconds the scheduled categories wait for the calendar refresh
QUICK_STEP_TIMEOUT = 90  # seconds; a slow data source can't keep a quick update "Updating…" forever
FRESH_SCAN_MINUTES = 60  # a full scan younger than this isn't repeated at start-up or by the auto scan


_background: set = set()


def background(coro) -> asyncio.Task:
    """Start a task nobody waits for. asyncio itself keeps only a weak reference to a task, so one
    that isn't held somewhere can be thrown away half-way through."""
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


# ---------------------------------------------------------------- building blocks

def spy_technicals(force: bool = False) -> dict:
    # Before the open the score uses the pre-market price (a provisional bar for today). This is
    # what the screen and a scan's prediction see; grading always uses the official daily closes.
    spy, src, provisional = get_daily_now(settings.ticker, force)
    vix, vix_src = get_daily("^VIX", force)
    if vix_src == "demo" and not settings.demo_mode:
        vix = None  # Yahoo sent no VIX: leave it out rather than score real SPY prices with a sample VIX
    lead = None
    if src != "demo" or settings.demo_mode:
        try:  # the biggest SPY stocks, the equal-weight S&P 500 and the 2-year yield (breadth.py)
            lead = breadth.fetch(force)
        except Exception:
            log.exception("leadership & breadth failed")
            lead = {}
    report = analyze(spy, vix, breadth=lead).to_dict()
    report["breadth"] = lead
    report["world"] = None
    if src != "demo" or settings.demo_mode:
        try:  # overnight futures, Asia, Europe, oil, the dollar, yields (world.py)
            report["world"] = world.fetch(force) or None
        except Exception:
            log.exception("world markets failed")
    report["data_source"] = src
    report["provisional"] = provisional
    report["computed_at"] = datetime.now(ET).isoformat()
    before = spy[spy.index.date < datetime.now(ET).date()]
    report["prev_close"] = float(before["Close"].iloc[-1]) if len(before) else None  # the last close before today
    # The same five parts scored on the 1-day (5-minute) and 1-week (15-minute) charts' bars. These are
    # shown and saved with each prediction; the overall score and the learning use the daily score.
    report["frames"], report["frames_missing"] = {}, {}
    use_vix = vix if src != "demo" or settings.demo_mode else None
    for attempt in (1, 2):
        for span in ("1d", "5d"):
            if report["frames"].get(span):
                continue
            try:
                report["frames"][span] = frame_technicals(settings.ticker, span, use_vix)
                if report["frames"][span] is None:
                    report["frames_missing"][span] = (
                        "Yahoo sent no 1-minute data" if not market_data.has_intraday(settings.ticker)
                        else "not enough intraday bars yet")
                else:
                    report["frames_missing"].pop(span, None)
            except Exception as exc:
                log.exception("technical score for the %s chart failed", span)
                report["frames"][span] = None
                report["frames_missing"][span] = f"error: {type(exc).__name__}"
        # A missing 1-minute download is usually a passing Yahoo hiccup: when a fresh download was asked
        # for (scans, quick updates), try once more before giving up on the 1 Day and 1 Week scores.
        if attempt == 1 and force and not settings.demo_mode and src != "demo" and report["frames_missing"] \
                and not market_data.has_intraday(settings.ticker):
            time.sleep(2)
            get_daily(settings.ticker, True)
            continue
        break
    if report["frames_missing"]:
        log.warning("chart scores missing: %s", report["frames_missing"])
    report["quote"] = latest_quote(settings.ticker) if src != "demo" else None
    # Is option premium cheap or expensive, and what is the market charging for the move to your expiry?
    report["vol_regime"], report["straddle"] = None, None
    if src != "demo" or settings.demo_mode:
        try:
            report["vol_regime"] = volatility.regime(spy, vix, volatility.vix_family(vix, force))
        except Exception:
            log.exception("volatility regime failed")
        try:
            report["straddle"] = volatility.expected_move(report["price"], report["vol_regime"]["vix"]
                                                          if report["vol_regime"] else None,
                                                          learning.trade_style(), force=force)
        except Exception:
            log.exception("straddle expected move failed")
    report["positioning"] = None
    if src != "demo" or settings.demo_mode:
        try:  # dealer gamma, walls, max pain, put/call, skew from the free option chain (positioning.py)
            report["positioning"] = positioning.fetch(report["price"], force) or None
        except Exception:
            log.exception("options positioning failed")
    return report


_STYLE_FOCUS = {
    "0dte": "trades 0DTE options (graded on the day's open-to-close move), so the intraday 1 Day chart "
            "matters most and the overnight gap matters least",
    "1-2dte": "trades 1-2 DTE options (graded on the close-to-close move), so today's session and the "
              "1 Week chart's swing both matter",
    "weekly": "trades weekly 3-7 DTE options (graded on the move over 5 trading days), so the 1 Week and "
              "120 Sessions charts matter more than intraday noise",
}


def _chart_lines(name: str, f: dict, score_note: str, prior: str) -> list[str]:
    ind, lv = f.get("indicators") or {}, f.get("levels") or {}
    lines = [f"### {name}: technical score {f['score']:+.0f} ({f['label']}){score_note}. Trend: {f['trend']}.",
             f"SMA20 {ind.get('sma20')}, SMA50 {ind.get('sma50')}, SMA200 {ind.get('sma200')}; EMA9 {ind.get('ema9')}; "
             f"RSI14 {ind.get('rsi14')}; MACD hist {ind.get('macd_hist')}; ATR14 {ind.get('atr14')}.",
             f"Nearest supports: {[x['price'] for x in (lv.get('supports') or [])[:3]]}; "
             f"nearest resistances: {[x['price'] for x in (lv.get('resistances') or [])[:3]]}; "
             f"{prior} range {lv.get('prior_day_low')}-{lv.get('prior_day_high')}."]
    lines += [f"Signal: {x['text']}" for x in (f.get("signals") or [])[:6]]
    return lines


def technical_summary(t: dict, model: dict | None = None) -> str:
    """The SPY chart picture for the AI's daily briefing: all three charts, and the learned mix of
    them that the overall day score uses, for the way the trader trades."""
    model = model or learning.load_model()
    style = learning.trade_style()
    frames = {s: f for s, f in (t.get("frames") or {}).items() if f}
    scores = learning.chart_scores(t.get("components"), t["score"], model, {s: f["score"] for s, f in frames.items()})
    mix = learning.mix_weights(model, scores)
    mixed = learning.mixed_tech(scores, model)
    names = learning.SPAN_NAMES
    lines = [
        f"SPY {t['price']} ({t['change_pct']:+.2f}% today). VIX {t['indicators'].get('vix')}.",
        f"The trader {_STYLE_FOCUS[style]}.",
        f"Technical score used in the overall day score: {mixed:+.0f} ({label_for(mixed)}) = learned chart mix "
        + " + ".join(f"{names[s]} {scores[s]:+.0f} x {mix[s] * 100:.0f}%" for s in learning.SPANS if s in mix)
        + ". The charts with the biggest share are the ones that have best predicted this trader's moves.",
    ]
    if "1d" in frames:
        lines += _chart_lines("1 Day chart (5-minute bars, today's session)", frames["1d"], "", "prior-day")
    if "5d" in frames:
        lines += _chart_lines("1 Week chart (15-minute bars, last 5 sessions)", frames["5d"], "", "prior-week")
    learned = f" (learned weights; {t['score']:+.0f} plain)" if round(scores["120"]) != round(t["score"]) else ""
    lines += _chart_lines("120 Sessions chart (daily bars)", {**t, "score": scores["120"], "label": label_for(scores["120"])},
                          learned, "prior-day")
    lines += volatility.summary_lines(t.get("vol_regime"), t.get("straddle"))
    if breadth.summary_line(t.get("breadth")):
        lines.append(breadth.summary_line(t.get("breadth")))
    lines += world.summary_lines(t.get("world"))
    lines += positioning.summary_lines(t.get("positioning"))
    return "\n".join(lines)


def today_et():
    return datetime.now(ET).date()


def latest_brief() -> dict | None:
    if settings.demo_mode:
        return sample_brief()
    return storage.load("brief_latest")


def grade_predictions(fresh: bool = False) -> int:
    """Grade finished predictions against real SPY closes and learn from them. `fresh` downloads the
    prices again instead of using the 5-minute cache (the end-of-day final grade does)."""
    if settings.demo_mode:
        return 0
    try:
        spy, src = settled_daily(settings.ticker, fresh)
        n = learning.update(spy, data_is_real=src != "demo")
        grade_state["error"] = None
    except Exception as exc:  # shown by the data health check, or no day would ever be graded unnoticed
        log.exception("grading predictions failed")
        grade_state["error"] = f"{type(exc).__name__}: {exc}"
        return 0
    if n:
        log.info("graded %d prediction(s) and updated the model", n)
    return n


def brief_age_minutes(brief: dict | None) -> float | None:
    if not brief:
        return None
    return (datetime.now(ET) - datetime.fromisoformat(brief["generated_at"])).total_seconds() / 60


def current_news_watch(brief: dict | None) -> dict | None:
    """The latest quick headline check, if it belongs to the current full scan."""
    if not brief:
        return None
    if settings.demo_mode:
        return sample_news_watch(brief)
    watch = storage.load("news_watch")
    return watch if watch and watch.get("since") == brief["generated_at"] else None


def current_model() -> dict:
    if settings.demo_mode:
        from .demo_data import demo_learning_history

        return demo_learning_history()[1]
    return learning.load_model()


def saved_prediction_summary() -> dict | None:
    """What Score History holds for the day being predicted, so the page can show it next to the
    live scores (which quick updates keep changing)."""
    if settings.demo_mode:  # a sample saved forecast, so the dashboard shows one
        p = learning._demo_today(learning.default_model())
        return {"target_date": p["target_date"], "scanned_at": p["scanned_at"], "overall": p["overall"],
                "tech_score": p["tech_score"], "news_score": p["news_score"], "frames": {}, "first_of_day": True,
                "graded": False, "forecast": p["forecast"]}
    p = learning.saved_prediction()
    if not p:
        return None
    return {"target_date": p["target_date"], "scanned_at": p["scanned_at"], "overall": p["overall"],
            "tech_score": p["tech_score"], "news_score": p["news_score"],
            "frames": {span: f["score"] for span, f in (p.get("tech_frames") or {}).items()},
            "first_of_day": learning.made_on_target_day(p), "graded": bool(p.get("outcome")),
            "forecast": p.get("forecast")}


def build_dashboard() -> dict:
    grade_predictions()
    tech = spy_technicals()
    brief = latest_brief()
    today = today_et()
    events_today = calendar_service.events_on(today)
    upcoming = [e for e in calendar_service.get_events(14) if e["date"] > today.isoformat()
                and e["importance"] == "high"][:8]
    high_impact_today = any(e["importance"] == "high" for e in events_today)

    model = current_model()
    blend = model["blend"]
    news = scoring.news_composite(brief["categories"], model["multipliers"]) if brief else 0.0
    # The technical score with the weights learned per part (trend, momentum, ...); the SPY page
    # shows both this and the plain score.
    tmult = model.get("tech_multipliers", {})
    for c in tech["components"]:
        m = tmult.get(c.get("key"), {})
        c["learned"] = m.get("pos" if c["score"] > 0 else "neg", 1.0) if c["score"] else 1.0
    tech["score_raw"] = tech["score"]
    tech["score"] = scoring.tech_breakdown(tech["components"], tmult)["score"]
    tech["label"] = label_for(tech["score"])
    # The day score's technical part: the learned mix of the three charts (what a scan saves and grades).
    frame_scores = {s: f["score"] for s, f in (tech.get("frames") or {}).items() if f}
    scores = learning.chart_scores(tech["components"], tech["score_raw"], model, frame_scores)
    mix = learning.mix_weights(model, scores)
    mix_score = learning.mixed_tech(scores, model)
    overall = scoring.overall_score(news, mix_score, blend["news"], blend["technicals"])
    align = scoring.alignment(news, mix_score)
    stale = bool(brief) and brief["generated_at"][:10] != today.isoformat()
    expected_move = tech.get("expected_move")
    vol = tech.get("vol_regime")

    # The dashboard's time-period toggle: the same day score and options posture built from one chart's
    # technical score instead of the learned mix (the default, and the one saved as the day's prediction).
    views = {"mix": {"technical_score": mix_score, "technical_label": label_for(mix_score),
                     "trend": " · ".join(f"{learning.SPAN_NAMES[s]} {scores[s]:+.0f} × {w * 100:.0f}%" for s, w in mix.items()),
                     "mix": {s: round(w, 4) for s, w in mix.items()}, "chart_scores": scores,
                     "overall": {"score": overall, "label": scoring.label_for(overall), "alignment": align},
                     "bias": scoring.trade_bias(overall, align, expected_move, high_impact_today, vol)}}
    for span in ("1d", "5d", "120"):
        f = tech if span == "120" else (tech.get("frames") or {}).get(span)
        if not f:
            views[span] = None
            continue
        v_score = scoring.overall_score(news, f["score"], blend["news"], blend["technicals"])
        v_align = scoring.alignment(news, f["score"])
        views[span] = {"technical_score": f["score"], "technical_label": f["label"], "trend": f["trend"],
                       "overall": {"score": v_score, "label": scoring.label_for(v_score), "alignment": v_align},
                       "bias": scoring.trade_bias(v_score, v_align, expected_move, high_impact_today, vol)}

    saved = saved_prediction_summary()
    return {
        "as_of": datetime.now(ET).isoformat(),
        "market_open_today": is_trading_day(today),
        "demo_mode": settings.demo_mode,
        "model": f"Ollama · {llm.model_name()}",
        "overall": {
            "score": overall,
            "label": scoring.label_for(overall),
            "news_score": news,
            "technical_score": mix_score,
            "chart_mix": {s: round(w, 4) for s, w in mix.items()},
            "trade_style": learning.trade_style(),
            "weights": {"news": blend["news"], "technicals": blend["technicals"]},
            "learning_updates": model.get("updates", 0),
            "alignment": align,
        },
        "bias": scoring.trade_bias(overall, align, expected_move, high_impact_today, vol),
        "views": views,
        "brief": brief,
        "brief_stale": stale,
        "technicals": tech,
        "saved_prediction": saved,
        "new_forecast": new_forecast(saved),
        "events_today": events_today,
        "recent_results": [e for e in calendar_service.recent_events(3) if e.get("result")],
        "upcoming_high_impact": upcoming,
        "health": health.summary(),
        "scan": scan_state,
        "news_watch": current_news_watch(brief),
        "quick": {**quick_state, "interval_minutes": user_settings.get()["quick_update_minutes"]},
    }


# ---------------------------------------------------------------- scan job

STALE_PRICE_MINUTES = 30


def bad_prices(tech: dict) -> str | None:
    """Why this scan's SPY prices can't be used for a prediction (None: they're fine). A prediction
    from made-up or old prices would be graded and learned from like any other."""
    if settings.demo_mode:
        return None
    if tech.get("data_source") == "demo":
        return "Yahoo sent no SPY prices, so the scan only had sample ones. Run a full scan again in a few minutes"
    age = market_data.price_age_minutes(settings.ticker)
    if tech.get("data_source") == "cache" and age is not None and age > STALE_PRICE_MINUTES:
        return f"the SPY download failed and the last prices are {age:.0f} minutes old. Run a full scan again in a few minutes"
    return None


def save_scan_results(brief: dict, tech: dict, day_forecast: dict | None = None) -> dict:
    """Save the brief and, if it's the first full scan of the trading day, its prediction and forecast."""
    storage.save("brief_latest", brief)
    storage.save(f"brief_{today_et().isoformat()}", brief)
    grade_predictions()
    if bad_prices(tech):
        return {"saved": False, "reason": bad_prices(tech)}
    rec = learning.record_prediction(brief, tech, learning.load_model(), forecast=day_forecast)
    if rec.get("kept") and day_forecast:  # a later scan of the day: the original forecast stays as it is
        storage.save(NEW_FORECAST_KEY, {"target_date": rec["target_date"], "forecast": day_forecast})
    return rec


NEW_FORECAST_KEY = "forecast_latest"  # the newest later scan's forecast: for the dashboard and phone only


def new_forecast(saved: dict | None) -> dict | None:
    """The latest later scan's forecast for the same day as the saved (original) one, or None. It never
    goes into Score History: only the original is graded and learned from."""
    if not saved or saved.get("graded"):
        return None
    if settings.demo_mode:
        return sample_new_forecast(saved["forecast"])
    latest = storage.load(NEW_FORECAST_KEY) or {}
    f = latest.get("forecast")
    if not f or latest.get("target_date") != saved["target_date"] or \
            datetime.fromisoformat(f["made_at"]) <= datetime.fromisoformat(saved["scanned_at"]):
        return None
    return f


async def make_day_forecast(brief: dict, tech: dict) -> dict | None:
    """Every full scan before the close predicts today's close (see forecast.py). The day's first one is
    saved and graded; a later scan's is shown below it (save_scan_results)."""
    if bad_prices(tech) or learning.prediction_blocked(datetime.now(ET)):
        return None
    model = learning.load_model()
    return await forecast.make(brief, tech, technical_summary(tech, model), calendar_service.events_on(today_et()),
                               model, learning.load_preds())


_scan_task: dict = {"task": None}  # the running scan, so "Stop scan" can cancel it


async def run_scan_job(trigger: str = "manual") -> None:
    """Run a full scan as its own task, so it can be stopped (stop_scan) without stopping whatever
    started it (the start-up check or the scheduled-scan loop)."""
    if scan_state["running"]:
        return
    scan_state.update(running=True, status="running", step=0, total=0, message="Starting scan", error=None,
                      trigger=trigger, history_kept_from=None, timing=None, filled=[], not_saved=None, results_found=None,
                      forecast=None, saving=False, final_graded=None, final_grade_at=None, checkpoint=None, started_at=datetime.now(ET).isoformat(), finished_at=None)
    task = asyncio.create_task(_scan_work(trigger))
    _scan_task["task"] = task
    try:
        await asyncio.wait({task})  # returns even when the scan is stopped
    except asyncio.CancelledError:  # whatever started the scan is shutting down: stop the scan too
        task.cancel()
        raise
    finally:
        _scan_task["task"] = None


def stop_scan() -> str:
    """Stop the running full scan. Returns "stopped", "not running" or "saving" (too late to stop)."""
    task = _scan_task["task"]
    if not scan_state["running"] or task is None or task.done():
        return "not running"
    if scan_state.get("saving"):
        return "saving"
    scan_state["message"] = "Stopping…"
    task.cancel()
    return "stopped"


async def _scan_work(trigger: str) -> None:
    from .news_agent import run_scan

    children: list[asyncio.Task] = []  # background parts of the scan, cancelled if it's stopped

    def progress(step: int, total: int, message: str) -> None:
        scan_state.update(step=step, total=total, message=message)

    try:
        if settings.demo_mode:  # a few seconds of steps, like a real scan (so Stop can be tried)
            for i, name in enumerate(["Collecting news", "Scoring categories", "Writing the daily summary"]):
                progress(i, 3, name)
                await asyncio.sleep(2)
            brief = sample_brief()
        else:
            from . import llm

            await llm.check_ready()  # fail fast if Ollama isn't running, before slower steps
            await final_grade_before_scan(progress)

            # The calendar and SPY's charts are only needed for the summary at the end, so they are
            # fetched at the same time as the news is downloaded and scored.
            # Every full scan refreshes the calendar, then looks up the actual results of events that
            # have happened (economic releases from the headlines, earnings from Yahoo Finance).
            async def fetch_market():
                return await asyncio.to_thread(spy_technicals, True)

            # The calendar is refreshed first: the categories with scheduled releases (inflation, the
            # Fed, economic data, earnings) check it to see if today is a release day (catalyst_schedule.py).
            calendar = asyncio.create_task(run_calendar_job())

            async def fetch_results():
                await calendar
                try:
                    found = await event_results.fill_all(calendar_service.fetched_events())
                    scan_state["results_found"] = found
                except Exception:
                    log.exception("looking up event results failed")

            market = asyncio.create_task(fetch_market())
            results = asyncio.create_task(fetch_results())
            children += [calendar, market, results]

            async def schedule():
                try:  # never waits long: with no fresh calendar the categories are scored as usual
                    await asyncio.wait_for(asyncio.shield(calendar), SCHEDULE_WAIT)
                except asyncio.TimeoutError:
                    log.warning("the calendar refresh is slow: using the calendar as last saved")
                return todays_schedule()

            async def context():
                t = await market
                try:  # the summary should know today's numbers, but never waits long for them
                    await asyncio.wait_for(asyncio.shield(results), RESULTS_WAIT)
                except Exception:
                    pass
                return technical_summary(t), calendar_service.recent_events(3) + calendar_service.events_on(today_et())

            try:
                sched = asyncio.create_task(schedule())
                children.append(sched)
                from .news_agent import build_on

                prev = build_on(latest_brief(), datetime.now(ET)) if user_settings.get()["incremental_scans"] else None
                brief = await run_scan(context(), progress, sched, prev)
            finally:
                if not market.done():
                    market.cancel()
            tech = await market
            try:
                await results
            except Exception:
                pass
            scan_state["timing"] = brief.get("timing")
            scan_state["incremental"] = brief.get("incremental")
            scan_state["message"] = "Forecasting today's close"
            try:
                day_forecast = await make_day_forecast(brief, tech)
            except Exception:
                log.exception("the day's forecast failed")
                day_forecast = None
            scan_state["forecast"] = day_forecast
            scan_state.update(message="Saving results and updating score history", saving=True)  # too late to stop
            rec = await asyncio.shield(asyncio.to_thread(save_scan_results, brief, tech, day_forecast))
            if rec and rec.get("saved") is False:
                scan_state["not_saved"] = rec.get("reason")  # evening, weekend or holiday: no prediction
            if rec and rec.get("kept"):
                scan_state["history_kept_from"] = rec.get("scanned_at")
                scan_state["checkpoint"] = bool(rec.get("checkpoint"))
                scan_state["filled"] = rec.get("filled") or []  # chart scores the first scan was missing
            background(notify_after_scan(rec))  # phone notification, never holds up the scan
        scan_state.update(step=scan_state["total"] or 1, total=scan_state["total"] or 1,
                          message="Scan finished", status="done")
        if not settings.demo_mode:
            background(run_health_checks(tech, after_scan=True))
    except asyncio.CancelledError:
        log.info("full scan stopped by the user")
        scan_state.update(message="Scan stopped – nothing from it was saved", status="stopped")
        raise
    except Exception as exc:
        log.exception("scan failed")
        scan_state["error"] = f"{type(exc).__name__}: {exc}"
        scan_state.update(message="Scan failed", status="failed")
        if not settings.demo_mode:
            background(run_health_checks(None, after_scan=True))
    finally:
        for t in children:
            if not t.done():
                t.cancel()
        scan_state.update(running=False, saving=False, finished_at=datetime.now(ET).isoformat())


CALENDAR_RETRY = timedelta(hours=1)  # an out-of-date calendar is retried by the quick update at most hourly


def calendar_due(now: datetime | None = None) -> bool:
    """Should the quick update refresh the calendar? Once a day, and again (hourly) while it's out of
    date, e.g. Sunday/Monday before the new week's economic releases have been fetched."""
    now = now or datetime.now(ET)
    updated = (storage.load("calendar") or {}).get("updated_at")
    if not updated or not updated.startswith(now.date().isoformat()):
        return True
    return bool(calendar_service.coverage(now.date())["problems"]) and \
        now - datetime.fromisoformat(updated) >= CALENDAR_RETRY


notify_state: dict = {"last_sent": None, "last_title": None, "error": None}


async def notify_after_scan(rec: dict | None) -> bool:
    """Send the phone notification after a full scan, if Settings asks for one (notify.py). Returns
    whether one was sent. Never raises: a failed notification mustn't affect the scan."""
    cfg = user_settings.get()
    if not cfg["notify_topic"] or settings.demo_mode:
        return False
    if learning.prediction_blocked(datetime.now(ET)):  # evening, overnight, weekend: nothing for today
        return False
    try:
        dash = await asyncio.to_thread(build_dashboard)
        first = bool(rec) and rec.get("saved") is not False and not rec.get("kept")  # the day's saved prediction
        if dash["technicals"].get("data_source") == "demo":  # never send sample prices as if they were real
            return False
        o, today = dash["overall"], today_et().isoformat()
        if not notify.should_send(cfg["notify_when"], first, o["score"], o["label"], today):
            return False
        title, msg, tags = notify.compose(dash, cfg["timezone"], "Morning scan" if first else "Updated scan")
        await asyncio.to_thread(notify.send, cfg["notify_topic"], title, msg, tags)
        notify.remember(o["score"], o["label"], today)
        notify_state.update(last_sent=datetime.now(ET).isoformat(), last_title=title, error=None)
        return True
    except Exception as exc:
        log.warning("the phone notification failed: %s", exc)
        notify_state["error"] = f"{type(exc).__name__}: {exc}"
        return False


def todays_schedule(now: datetime | None = None) -> dict:
    """Which news categories have a scheduled release today (see catalyst_schedule.py)."""
    now = now or datetime.now(ET)
    start = catalyst_schedule.window_start(now)
    events = calendar_service.get_events((now.date() - start).days + catalyst_schedule.LOOKAHEAD_DAYS, start)
    cov = calendar_service.coverage(now.date())
    if cov["problems"] and calendar_state.get("error"):  # say why it's out of date
        cov["problems"].append(f"the refresh just now failed ({calendar_state['error']})")
    return catalyst_schedule.build(events, cov, now)


async def run_calendar_job(force_earnings: bool = False) -> None:
    if settings.demo_mode:
        return
    if calendar_state["running"]:  # already being refreshed (e.g. by a quick update): wait for that one
        while calendar_state["running"]:
            await asyncio.sleep(0.5)
        return
    calendar_state.update(running=True, error=None)
    try:
        # the economic feed now (a scan waits for it); the earnings dates of SPY's top 50, which take
        # about a minute, in the background when they're due
        await calendar_service.refresh(with_earnings=False)
    except Exception as exc:
        log.exception("calendar refresh failed")
        calendar_state["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        calendar_state["running"] = False
    if force_earnings or calendar_service.earnings_due():
        start_earnings_job()


earnings_state: dict = {"running": False, "error": None, "task": None}


def start_earnings_job() -> None:
    if earnings_state["running"]:
        return
    earnings_state.update(running=True, error=None)

    async def job():
        try:
            await calendar_service.refresh_earnings()
        except Exception as exc:
            log.warning("earnings dates refresh failed: %s", exc)
            earnings_state["error"] = str(exc)
        finally:
            earnings_state["running"] = False
    earnings_state["task"] = asyncio.get_running_loop().create_task(job())


async def run_quick_update() -> None:
    """The lightweight refresh between full scans: SPY data, calendar, grading and a headline
    check. No AI calls, so it can run while a full scan is going and doesn't load the GPU."""
    if quick_state["running"]:
        return
    quick_state.update(running=True, step="Starting", error=None)
    problems = []

    async def step(name, fn, *args):
        quick_state["step"] = name
        try:
            return await asyncio.wait_for(asyncio.to_thread(fn, *args), QUICK_STEP_TIMEOUT)
        except asyncio.TimeoutError:
            log.warning("quick update: %s took longer than %ss; skipped", name, QUICK_STEP_TIMEOUT)
            problems.append(f"{name} timed out")
        except Exception as exc:
            log.exception("quick update: %s failed", name)
            problems.append(f"{name}: {type(exc).__name__}: {exc}")
        return None

    try:
        if not settings.demo_mode:
            tech = await step("Refreshing SPY prices", spy_technicals, True)  # fresh download, not the cache
            quick_state["prices_at"] = datetime.now(ET).isoformat()  # lets the page show new prices right away
            if calendar_due():
                quick_state["step"] = "Refreshing calendar"
                try:
                    await asyncio.wait_for(run_calendar_job(), QUICK_STEP_TIMEOUT)
                except asyncio.TimeoutError:
                    problems.append("calendar refresh timed out")
            await step("Grading past predictions", grade_predictions)
            background(send_final_grades())  # its AI explanation runs in the background
            brief = latest_brief()
            if brief:
                watch = await step("Checking headlines", news_watch.check, brief)
                if watch and latest_brief() and latest_brief()["generated_at"] == brief["generated_at"]:
                    storage.save("news_watch", watch)
                if watch:  # headlines out after today's prediction: known before the open, or during the session
                    await step("Saving new headlines", learning.log_later_news, watch)
            await run_health_checks(tech)
    finally:
        quick_state.update(running=False, step="", last_run=datetime.now(ET).isoformat(),
                           error="; ".join(problems) or None)


review_state: dict = {"running": False, "last_sent": None, "last_title": None, "error": None}


async def send_final_grades(now: datetime | None = None) -> int:
    """Each newly graded day: explain why the call was right or wrong (saved with the day) and send it
    to the phone. Once per day, whichever grading got there first. Never raises."""
    if settings.demo_mode or review_state["running"]:
        return 0
    review_state["running"] = True
    sent = 0
    try:
        cfg = user_settings.get()
        for rec in await asyncio.to_thread(lambda: day_review.to_send(learning.load_preds(), now)):
            review = rec.get("review") or await day_review.explain(rec)
            if not rec.get("review"):
                await asyncio.to_thread(learning.save_review, rec["target_date"], review)
            if cfg.get("notify_final_grade") and cfg.get("notify_topic"):
                title, msg, tags = day_review.compose(rec, review)
                try:
                    await asyncio.to_thread(notify.send, cfg["notify_topic"], title, msg, tags)
                except Exception as exc:  # try again at the next grading (the review is already saved)
                    log.warning("the final grade notification failed: %s", exc)
                    review_state["error"] = f"{type(exc).__name__}: {exc}"
                    break
                review_state.update(last_sent=datetime.now(ET).isoformat(), last_title=title, error=None)
                sent += 1
            day_review.mark_sent(rec["target_date"])
    except Exception:
        log.exception("final grade review failed")
    finally:
        review_state["running"] = False
    return sent


health_state: dict = {"running": False, "error": None}


async def run_health_checks(tech: dict | None, after_scan: bool = False, now: datetime | None = None) -> dict:
    """Check every data source (health.py), save the result and alert the phone about confirmed
    problems and fixes. Never raises: a broken check must not break an update or a scan."""
    if settings.demo_mode or health_state["running"]:
        return {}
    health_state["running"] = True
    now = now or datetime.now(ET)
    try:
        results: dict = {}
        if tech is not None or not after_scan:
            results.update(health.check_market(tech, now))
        results.update(health.check_calendar(calendar_service.coverage(now.date()), calendar_service.fetched_events(),
                                             earnings_state.get("error"), now))
        if after_scan:
            results.update(health.check_news(news_sources.take_stats()))
            results.update(health.check_scan(scan_state, grade_state))
        else:
            results.update(health.check_scan(None, grade_state))
        changes = await asyncio.to_thread(health.record, results, now)
        await alert_health(changes)
        health_state["error"] = None
        return changes
    except Exception as exc:
        log.exception("data health check failed")
        health_state["error"] = f"{type(exc).__name__}: {exc}"
        return {}
    finally:
        health_state["running"] = False


async def alert_health(changes: dict) -> bool:
    cfg = user_settings.get()
    msg = health.message(changes)
    if not msg or not cfg.get("notify_data_problems") or not cfg.get("notify_topic"):
        return False
    title, text, tags, priority = msg
    try:
        await asyncio.to_thread(notify.send, cfg["notify_topic"], title, text, tags, priority)
        return True
    except Exception as exc:
        log.warning("data health notification failed: %s", exc)
        health.not_delivered(changes)
        return False


def full_scan_is_fresh() -> bool:
    age = brief_age_minutes(latest_brief())
    return age is not None and age < FRESH_SCAN_MINUTES


async def startup_tasks() -> None:
    """Full scan when the program starts, unless one just ran (gear menu: "Full scan at start-up").
    Outside pre-market and the session (evening, overnight, weekend) it only runs when a final grade
    still needs saving (a full scan after the close does that first); otherwise just a quick update."""
    if user_settings.get()["scan_on_start"] and not settings.demo_mode:
        now = datetime.now(ET)
        closed = learning.prediction_blocked(now)
        if closed and latest_brief() and not await asyncio.to_thread(learning.final_grade_pending, now):
            # evening, overnight, weekend: nothing to predict and no final grade to save
            log.info("start-up: the market is closed and there's no final grade to save; no full scan")
            scan_state.update(status="skipped", trigger="start-up", started_at=now.isoformat(),
                              finished_at=now.isoformat(),
                              message="Start-up: the market is closed, so no automatic full scan "
                                      "(today's final grade is already saved, or there's none to save). "
                                      "Click “Run full scan” if you want one anyway.")
            await run_quick_update()
        elif closed and latest_brief():
            log.info("start-up: the market is closed, but a final grade is still waiting; running a full scan")
            await run_scan_job("start-up")
        elif full_scan_is_fresh():
            age = round(brief_age_minutes(latest_brief()))
            log.info("start-up: last full scan is %d minutes old; doing a quick update instead", age)
            now = datetime.now(ET).isoformat()
            scan_state.update(status="skipped", trigger="start-up", started_at=now, finished_at=now,
                              message=f"Start-up: the last full scan was {age} min ago, so only a quick update "
                                      "ran. Click “Run full scan” for a new full scan.")
            await run_quick_update()
        else:
            log.info("start-up: running a full scan")
            await run_scan_job("start-up")


async def keep_going(what: str, fn) -> None:
    """One round of a background loop. An unexpected error is logged and the loop carries on: without
    this, one bad moment would silently end the scheduled scans or grading until the next restart."""
    try:
        await fn()
    except Exception:
        log.exception("%s failed; trying again at the next round", what)


async def quick_update_timer() -> None:
    """Quick update every N minutes (gear menu; 0 = off), checked every QUICK_TICK_SECONDS."""
    last = datetime.now(ET)

    async def tick():
        nonlocal last
        minutes = user_settings.get()["quick_update_minutes"]
        if minutes and (datetime.now(ET) - last).total_seconds() >= minutes * 60:
            try:
                await run_quick_update()
            finally:
                last = datetime.now(ET)
    while True:
        await asyncio.sleep(QUICK_TICK_SECONDS)
        await keep_going("the quick update", tick)


def auto_scan_due(now: datetime, cfg: dict, last_run: datetime | None) -> bool:
    """Is a scheduled full scan due? The first one of each trading day at the scheduled time; then, if
    Settings says to repeat it, again every N minutes until the close. `last_run`: when the last
    scheduled scan (or a manual scan that counted as one) started."""
    if not cfg["auto_scan_enabled"] or not is_trading_day(now.date()):
        return False
    hh, mm = (int(x) for x in cfg["auto_scan_time_et"].split(":"))
    if (now.hour, now.minute) < (hh, mm) or (now.hour, now.minute) >= market_close(now.date()):
        return False
    if last_run is None or last_run.astimezone(ET).date() != now.date():
        return True  # the day's first scheduled scan
    repeat = cfg.get("auto_scan_repeat_minutes") or 0
    return bool(repeat) and (now - last_run).total_seconds() >= repeat * 60


def next_auto_scan(now: datetime, cfg: dict, last_run: datetime | None) -> datetime | None:
    """When the next scheduled full scan will start (for Settings), or None when none is scheduled."""
    if not cfg["auto_scan_enabled"]:
        return None
    hh, mm = (int(x) for x in cfg["auto_scan_time_et"].split(":"))
    repeat = cfg.get("auto_scan_repeat_minutes") or 0
    day = now.date()
    for _ in range(10):
        if is_trading_day(day):
            first = datetime.combine(day, datetime.min.time()).replace(hour=hh, minute=mm, tzinfo=ET)
            close = datetime.combine(day, datetime.min.time()).replace(
                hour=market_close(day)[0], minute=market_close(day)[1], tzinfo=ET)
            if day != now.date() or last_run is None or last_run.astimezone(ET).date() != day:
                when = max(first, now) if day == now.date() else first
            elif repeat:
                when = max(last_run + timedelta(minutes=repeat), now)
            else:
                when = close
            if when < close:
                return when
        day += timedelta(days=1)
    return None


# The day's final grade, run on its own at the time chosen in Settings ("Final grade"): fresh prices,
# then grading and learning. If the program wasn't running then, it happens as soon as it starts.
grade_state: dict = {"last_run": None, "graded": 0, "error": None, "step": None, "day": None}


def final_grade_due(now: datetime, last_day) -> bool:
    today = now.astimezone(ET).date()
    return is_trading_day(today) and last_day != today and now >= learning.grade_time(today)


async def check_surprise_news(final_check: bool = True) -> int:
    """Before the final grade: one last headline check, then one AI call per day with headlines logged
    after its scan, scoring how much new market-moving news they held (see learning.surprise_explained)."""
    from .news_agent import score_late_news

    brief = latest_brief()
    if final_check and brief:
        try:
            watch = await asyncio.wait_for(asyncio.to_thread(news_watch.check, brief), QUICK_STEP_TIMEOUT)
            await asyncio.to_thread(learning.log_later_news, watch)
        except Exception:
            log.exception("final headline check failed")
    n = 0
    for rec in await asyncio.to_thread(learning.surprise_due):
        grade_state["step"] = f"Scoring news after the scan for {rec['target_date']}"
        surprise = await score_late_news(rec)
        await asyncio.to_thread(learning.save_surprise, rec["target_date"], surprise)
        log.info("late news for %s: %s %s", rec["target_date"], surprise["status"], surprise.get("score"))
        n += 1
    grade_state["step"] = None
    return n


async def final_grade_before_scan(progress) -> None:
    """A full scan after the close is also the day's final grade, whatever time Settings has for it.
    It runs first, so the late-news check still compares with the morning's scan, not this one."""
    when = await asyncio.to_thread(learning.request_early_grade)
    if when and when > datetime.now(ET):  # closed less than 15 minutes ago: the official close isn't in yet
        scan_state["final_grade_at"] = when.isoformat()
        return
    if not await asyncio.to_thread(learning.final_grade_waiting):
        return
    progress(0, 0, "Final grade: checking the close and the news since the morning scan")
    grade_state["day"] = today_et()
    n = await run_final_grade()
    scan_state["final_graded"] = n


_final_grade_lock = asyncio.Lock()  # the scheduled final grade and a scan's never run at the same time


async def run_final_grade() -> int:
    async with _final_grade_lock:
        return await _run_final_grade()


async def _run_final_grade() -> int:
    try:
        await check_surprise_news()
        n = await asyncio.to_thread(grade_predictions, True)
        grade_state.update(last_run=datetime.now(ET).isoformat(), graded=n)
        log.info("final grade at the close: %d prediction(s) graded", n)
        background(send_final_grades())  # the AI's explanation mustn't hold up a scan
        return n
    except Exception as exc:
        log.exception("final grade failed")
        grade_state.update(last_run=datetime.now(ET).isoformat(), graded=0, error=f"{type(exc).__name__}: {exc}")
        return 0


async def final_grade_loop() -> None:
    try:  # a day that closed while the program was off: score its late news before anything grades it
        if await asyncio.to_thread(learning.surprise_due):
            await check_surprise_news(final_check=False)
            await asyncio.to_thread(grade_predictions)
        background(send_final_grades())  # a grade saved while the program was off is still sent
    except Exception:
        log.exception("late-news check at start-up failed")

    async def tick():
        now = datetime.now(ET)
        if final_grade_due(now, grade_state.get("day")):
            grade_state["day"] = now.date()
            await run_final_grade()
    while True:
        await keep_going("the final grade", tick)
        await asyncio.sleep(60)


auto_state: dict = {"last_run": None}  # when the last scheduled full scan started


async def auto_scan_loop() -> None:
    """Run the scheduled full scan: once each trading day at the scheduled time, then (Settings,
    "Repeat the full scan") every N minutes until the close. A scan that just ran (by hand or at
    start-up) counts, so scans don't pile up."""
    async def tick():
        now = datetime.now(ET)
        cfg = user_settings.get()
        if auto_scan_due(now, cfg, auto_state["last_run"]):
            auto_state["last_run"] = now
            repeat = cfg.get("auto_scan_repeat_minutes") or 0
            fresh = min(FRESH_SCAN_MINUTES, repeat) if repeat else FRESH_SCAN_MINUTES
            age = brief_age_minutes(latest_brief())
            if scan_state["running"]:
                log.info("scheduled scan skipped: a full scan is running")
            elif age is not None and age < fresh - 2:
                # a scan ran a moment ago: count it, so the next repeat is measured from it
                auto_state["last_run"] = datetime.fromisoformat(latest_brief()["generated_at"]).astimezone(ET)
                log.info("scheduled scan skipped: a full scan ran %d minutes ago", round(age))
            else:
                log.info("scheduled full scan starting")
                await run_scan_job("auto")
    while True:
        await keep_going("the scheduled scan", tick)
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(_: FastAPI):
    log.info("SPY Options Desk version %s", APP_VERSION)
    tasks = [asyncio.create_task(keep_going("the start-up check", startup_tasks)), asyncio.create_task(quick_update_timer())]
    if not settings.demo_mode:
        tasks.append(asyncio.create_task(auto_scan_loop()))
        tasks.append(asyncio.create_task(final_grade_loop()))
    yield
    for t in tasks:
        t.cancel()


# ---------------------------------------------------------------- routes

app = FastAPI(title="SPY Options Desk", lifespan=lifespan)


@app.middleware("http")
async def same_site_only(request, call_next):
    """Changes only from the app's own page. Any website open in the browser can send requests to
    localhost; without this one could start scans or reset the learning."""
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD", "OPTIONS") and origin is not None \
            and urlsplit(origin).netloc != request.headers.get("host"):
        return JSONResponse({"detail": "requests from other websites aren't allowed"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def no_cache(request, call_next):
    """The browser must never show an old copy of the data (e.g. a prediction that was just deleted)."""
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/dashboard")
async def dashboard():
    return await asyncio.to_thread(build_dashboard)


@app.get("/api/spy")
async def spy():
    return await asyncio.to_thread(spy_technicals)


@app.get("/api/spy/intraday")
async def spy_intraday(span: str = "1d"):
    if span not in ("1d", "5d"):
        raise HTTPException(400, "span must be 1d or 5d")
    return await asyncio.to_thread(intraday_chart, settings.ticker, span)


@app.post("/api/scan")
async def start_scan():
    if scan_state["running"]:
        raise HTTPException(409, "a scan is already running")
    background(run_scan_job())
    return {"started": True}


@app.post("/api/scan/stop")
async def stop_scan_endpoint():
    result = stop_scan()
    if result == "saving":
        raise HTTPException(409, "The scan is already saving its results – it will finish in a moment.")
    return {"result": result}


@app.get("/api/scan")
async def scan_status():
    return scan_state


@app.get("/api/calendar")
async def calendar(days: int = 60):
    days = max(1, min(days, 365))
    cached = storage.load("calendar") or {}
    start = today_et() - timedelta(days=35)  # include earlier dates of the visible month
    return {"events": calendar_service.get_events(days + 35, start), "updated_at": cached.get("updated_at"),
            "refresh": {**calendar_state, "running": calendar_state["running"] or earnings_state["running"],
                        "earnings_running": earnings_state["running"],
                        "error": calendar_state.get("error") or earnings_state.get("error")},
            "demo_mode": settings.demo_mode,
            "coverage": calendar_service.coverage(today_et())}


@app.post("/api/calendar/refresh")
async def calendar_refresh():
    if settings.demo_mode:
        raise HTTPException(400, "calendar refresh is disabled in demo mode")
    if calendar_state["running"]:
        raise HTTPException(409, "calendar refresh already running")
    background(run_calendar_job(force_earnings=True))
    return {"started": True}


@app.post("/api/quick-update")
async def quick_update():
    if quick_state["running"]:
        raise HTTPException(409, "a quick update is already running")
    background(run_quick_update())
    return {"started": True}


@app.get("/api/version")
async def version():
    """start.bat checks this: an older copy still running after an update is restarted."""
    return {"app": "SPY Options Desk", "version": APP_VERSION}


def _settings_out(values: dict) -> dict:
    nxt = next_auto_scan(datetime.now(ET), user_settings.get(), auto_state["last_run"])
    return {**values, "app_version": APP_VERSION, "next_auto_scan": nxt.isoformat() if nxt else None,
            "notify_status": notify_state}


@app.get("/api/health")
async def data_health():
    """Every data check's latest state, the recent problems and a report to copy (header → Data health)."""
    return {**health.details(), "running": health_state["running"], "error": health_state["error"]}


@app.post("/api/health/check")
async def data_health_check():
    """Run the checks now on fresh data (the Data health panel's "Check now")."""
    if settings.demo_mode:
        raise HTTPException(400, "data checks are off in demo mode")
    tech = await asyncio.to_thread(spy_technicals, True)
    await run_health_checks(tech)
    return await data_health()


@app.get("/api/ai/models")
async def ai_models_list():
    """Installed Ollama models, the one in use, and the suggested bigger one (Settings → AI)."""
    return await ai_models.overview()


@app.post("/api/ai/pull")
async def ai_models_pull(body: dict):
    try:
        return ai_models.start_pull(str((body or {}).get("model") or ""))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/notify/test")
async def notify_test(body: dict | None = None):
    """Send a test notification (with today's scores) to the topic in Settings, or the one given."""
    topic = notify.normalize_topic(str((body or {}).get("topic") or user_settings.get()["notify_topic"]))
    if not topic:
        raise HTTPException(400, "Enter a topic name first, or click Make one up.")
    if notify.topic_problem(topic):
        raise HTTPException(400, notify.topic_problem(topic) + ".")
    try:
        dash = await asyncio.to_thread(build_dashboard)
        title, msg, tags = notify.compose(dash, user_settings.get()["timezone"], "Test")
    except Exception:  # no scan yet, or no prices: still check the phone receives it
        title, msg, tags = "SPY Options Desk - Test", "Notifications work. Scores arrive after the next full scan.", ""
    try:
        await asyncio.to_thread(notify.send, topic, title, msg, tags)
    except Exception as exc:
        log.warning("test notification to ntfy failed: %s: %s", type(exc).__name__, exc)
        raise HTTPException(502, f"Your computer couldn't send it ({type(exc).__name__}: {exc}). "
                                 "Check the internet connection, or whether a firewall or antivirus blocks Python.")
    log.info("test notification sent to ntfy topic %s", topic)
    return {"sent": True, "title": title, "url": notify.topic_url(topic)}


@app.get("/api/notify/new-topic")
async def notify_new_topic():
    return {"topic": notify.new_topic()}


@app.get("/api/settings")
async def get_settings():
    return _settings_out(user_settings.public())


@app.put("/api/settings")
async def put_settings(changes: dict):
    try:
        return _settings_out(user_settings.update(changes))
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/status")
async def status():
    """What's running right now; the page polls this so it notices scans started by the program."""
    return {"scan": scan_state, "quick": quick_state, "grade": grade_state}


@app.get("/api/quick-update")
async def quick_update_status():
    return quick_state


@app.get("/api/history")
async def history():
    await asyncio.to_thread(grade_predictions)
    return await asyncio.to_thread(learning.history_payload)


@app.post("/api/chat")
async def ask(body: dict):
    """Stream an answer from the local model as newline-separated JSON events."""
    messages = body.get("messages") or []
    if not isinstance(messages, list) or not any(m.get("role") == "user" for m in messages if isinstance(m, dict)):
        raise HTTPException(400, "send at least one question")
    page = body.get("page") if body.get("page") in chat.PAGES else "dashboard"
    dash = await asyncio.to_thread(build_dashboard)
    try:
        hist = await asyncio.to_thread(learning.history_payload)
    except Exception:
        log.exception("chat: couldn't load the score history")
        hist = None
    messages = [m for m in messages if isinstance(m, dict)]
    asked = " ".join(str(m.get("content", "")) for m in messages[-6:] if m.get("role") == "user")
    chart = body.get("chart") if body.get("chart") in chat.DASH_VIEWS else None
    convo = chat.build_messages(chat.snapshot(dash, hist, page, asked, chart), messages)

    async def events():
        async for ev in chat.stream_answer(convo):
            yield json.dumps(ev) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


@app.delete("/api/history/{target_date}")
async def delete_prediction(target_date: str):
    """Delete one day's prediction; if it was already learned from, the learning is rebuilt without it."""
    if settings.demo_mode:
        raise HTTPException(400, "deleting predictions is disabled in demo mode")
    try:
        return await asyncio.to_thread(learning.delete_prediction, target_date)
    except KeyError:
        raise HTTPException(404, f"no prediction saved for {target_date}")


@app.post("/api/learning/reset")
async def learning_reset():
    if settings.demo_mode:
        raise HTTPException(400, "learning reset is disabled in demo mode")
    return await asyncio.to_thread(learning.reset)


app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


@app.middleware("http")
async def no_stale_frontend(request, call_next):
    """Make browsers re-check the page, CSS and JS on every load, so an update shows up immediately."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/")
async def index():
    # Version-stamp the CSS/JS links with the files' modification times as a second guard against caching.
    html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
    for name in ("styles.css", "candles.js", "app.js"):
        v = int((FRONTEND_DIR / name).stat().st_mtime)
        html = html.replace(f"/static/{name}", f"/static/{name}?v={v}")
    return HTMLResponse(html)
