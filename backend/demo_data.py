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
    "fed_rates": (22, 0.6, "Fed speakers lean patient; 10-year yield eases to 4.12%",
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


# how the scan treated the categories with scheduled releases (catalyst_schedule.py)
_MODES = {
    "fed_rates": {"mode": "off_day", "next_release": "FOMC Minutes (in 6 days)"},
    "inflation": {"mode": "quiet", "quiet": True, "next_release": "CPI m/m (Thursday)"},
    "economy": {"mode": "release", "release_events": ["Unemployment Claims", "ISM Services PMI"]},
    "earnings": {"mode": "release", "release_events": ["NVDA earnings"]},
}


def sample_brief() -> dict:
    cats = []
    for c in CATEGORIES:
        score, conf, headline, rationale = _SAMPLE[c.key]
        mode = _MODES.get(c.key, {"mode": "always"})
        if mode.get("quiet"):
            score, conf = 0, 0.0
            headline, rationale = "Quiet: no scheduled release, no fresh news", rationale + \
                " Nothing new in the last 18 hours, so it was skipped and left out of the news score."
        cats.append({"key": c.key, "name": c.name, "score": score, "confidence": conf, "headline": headline,
                     "rationale": rationale, "key_events": [] if mode.get("quiet") else [headline],
                     "sources": [], **mode})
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

    prev = today - timedelta(days=1)
    while not is_trading_day(prev):
        prev -= timedelta(days=1)

    return [
        {"date": prev.isoformat(), "time_et": "8:30 AM ET", "title": "Retail Sales m/m", "category": "economy",
         "importance": "high", "notes": "Forecast 0.3%, previous 0.1%", "forecast": "0.3%", "previous": "0.1%",
         "actual": "0.6%", "source": "econ-feed"},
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


def demo_learning_history(days: int = 250, seed: int = 3):
    """Simulate a scan history so the Score History tab can be explored in demo mode.

    The simulated market has hidden sensitivities (it reacts 1.7x harder to bearish geopolitical
    news and 1.4x harder to bullish earnings than the scores suggest, shrugs off bullish sentiment,
    follows momentum 1.6x and VIX readings 0.4x), so the learning can be seen discovering them.
    Nothing here is saved.
    """
    import numpy as np

    from . import learning
    from .market_calendar import is_trading_day

    hidden = {("geopolitics", "neg"): 1.7, ("earnings", "pos"): 1.4, ("sentiment", "pos"): 0.5}
    # ...and on the chart side, momentum readings matter 1.6x more than scored and VIX readings 0.4x.
    tech_hidden = {"momentum": 1.6, "volatility": 0.4}
    tech_weights = {"trend": 0.30, "momentum": 0.20, "short_term": 0.15, "support_resistance": 0.20, "volatility": 0.15}
    rng = np.random.default_rng(seed)
    trng = np.random.default_rng(seed + 1000)  # scan timing and later news (kept apart so the market is unchanged)
    srng = np.random.default_rng(seed + 2000)  # surprise days (big news after the scan)
    frng = np.random.default_rng(seed + 3000)  # the simulated AI close forecast
    mrng = np.random.default_rng(seed + 4000)  # release days of the scheduled categories
    model = learning.default_model()
    model["log"] = []
    preds, price = [], 480.0
    d = datetime.now(ET).date()
    dates = []
    while len(dates) < days:
        d -= timedelta(days=1)
        if is_trading_day(d):
            dates.append(d)
    for day in reversed(dates):
        cats = []
        for c in CATEGORIES:
            quiet = rng.random() < 0.55
            score = int(rng.normal(0, 8)) if quiet else int(np.clip(rng.normal(0, 40), -95, 95))
            conf = round(float(rng.uniform(0.4, 0.9)), 2)
            extra = {}
            if c.key in _MODES:  # scheduled categories: about 1 day in 4 is a release day
                if mrng.random() < 0.25:
                    extra = {"mode": "release"}
                elif abs(score) < 20:
                    extra, score, conf = {"mode": "quiet", "quiet": True}, 0, 0.0
                else:
                    extra = {"mode": "off_day"}
            cats.append({"key": c.key, "score": score, "confidence": conf, "headline": _SAMPLE[c.key][2], **extra})
        from .technicals import TECH_PARTS

        comps = [{"key": k, "name": TECH_PARTS[k], "weight": w, "detail": "",
                  "score": round(float(np.clip(rng.normal(0, 45), -100, 100)), 1)} for k, w in tech_weights.items()]
        tech = learning.scoring.tech_breakdown(comps)["score"]
        true_tech = sum(c["score"] * tech_hidden.get(c["key"], 1.0) * c["weight"] for c in comps)
        true_mult = {c["key"]: c["score"] * hidden.get((c["key"], "pos" if c["score"] > 0 else "neg"), 1.0)
                     for c in cats}
        true_news = learning.scoring.news_composite(
            [{**c, "score": int(np.clip(true_mult[c["key"]], -100, 100))} for c in cats])
        day_noise = rng.normal(0, 18)  # what neither the news nor the daily chart can see
        # About 1 day in 25 big news breaks mid-session (a "surprise day") and moves SPY hard.
        shock = float(srng.choice([-1, 1]) * srng.uniform(55, 90)) if srng.random() < 0.04 else 0.0
        true_score = 0.6 * true_news + 0.4 * true_tech + day_noise + shock
        em = float(rng.uniform(0.7, 1.2))
        ret = true_score / learning.POINTS_PER_EXPECTED_MOVE * em
        prev, price = price, price * (1 + ret / 100)
        # Simulated 1-day and 1-week chart scores: in this simulated market the 1-day chart reads the day
        # fairly well and the 1-week chart barely at all, so the chart mix learns to favour 1 Day.
        # (The 1-day chart picks up part of the day's move the news and daily chart miss.)
        frames = {"1d": round(float(np.clip(1.5 * day_noise + rng.normal(0, 25), -100, 100)), 1),
                  "5d": round(float(np.clip(0.3 * day_noise + rng.normal(0, 40), -100, 100)), 1)}
        news, overall = learning.predict(cats, tech, model, comps, frames, "1-2dte")
        scores = learning.chart_scores(comps, tech, model, frames)
        # About 1 day in 6 the scan only ran mid-morning, after SPY had already made part of its move.
        late = trng.random() < 0.17
        at_scan = prev * (1 + 0.4 * ret / 100) if late else prev
        rec = {"target_date": day.isoformat(),
               "scanned_at": datetime.combine(day, datetime.min.time()).replace(
                   hour=10 if late else 8, minute=40 if late else 45, tzinfo=ET).isoformat(),
               "categories": cats, "news_score": news, "tech_score": learning.tech_score(comps, tech, model),
               "tech_raw": tech, "tech_components": comps,
               "tech_indicators": {"rsi14": round(50 + comps[1]["score"] / 4, 1), "vix": round(16 - comps[4]["score"] / 10, 1)},
               "tech_frames": {s_: {"score": v, "label": learning.label_for(v), "trend": None, "components": [],
                                    "indicators": {}} for s_, v in frames.items()},
               "tech_mix_score": learning.mixed_tech(scores, model, "1-2dte"),
               "chart_mix": {s_: round(w, 4) for s_, w in learning.mix_weights(model, scores, "1-2dte").items()},
               "horizon": "1-2dte",
               "overall": overall,
               "label": learning.label_for(overall), "spy_at_scan": round(at_scan, 2), "expected_move_pct": round(em, 3),
               "learned": True}
        rec["timing"] = learning.scan_timing(rec)
        act = learning.actual_score(ret, em)
        rec["outcome"] = {"close": round(price, 2), "prev_close": round(prev, 2), "return_pct": round(ret, 2),
                          "actual_score": act, "actual_label": learning.label_for(act),
                          "error": round(act - overall, 1),
                          "direction_hit": (abs(act) < 20) if abs(overall) < 20 else ((overall > 0) == (ret > 0))}
        after = learning._after_scan(rec, price, prev)
        if late:  # pre-open scans saw no part of the move, so "after the scan" is the whole move
            rec["outcome"]["after_scan"] = after
        rec["component_grades"] = learning.component_grades(rec)
        if trng.random() < 0.5:  # headlines that came out after the scan (quick updates log these)
            k = trng.choice(list(_SAMPLE))
            rec["later_news"] = [{"category": k, "title": f"Update: {_SAMPLE[k][2]}", "source": "Reuters", "url": "",
                                  "published": datetime.combine(day, datetime.min.time()).replace(
                                      hour=12, minute=20, tzinfo=ET).isoformat(),
                                  "phase": "session"}]
        if shock:
            news_line = ("Breaking: US announces military strikes; markets slide" if shock < 0
                         else "Breaking: Fed announces surprise emergency rate cut")
            rec["later_news"] = (rec.get("later_news") or []) + [{
                "category": "geopolitics" if shock < 0 else "fed_rates", "title": news_line, "source": "Reuters", "url": "",
                "published": datetime.combine(day, datetime.min.time()).replace(hour=12, minute=5, tzinfo=ET).isoformat(),
                "phase": "session"}]
            rec["surprise"] = {"status": "scored", "score": round(shock * 0.9), "headline": news_line,
                               "categories": [], "headlines": len(rec["later_news"])}
            target = (rec["outcome"].get("after_scan") or rec["outcome"])["actual_score"]
            explained = learning.surprise_explained(rec, overall, target)
            if explained:
                rec["outcome"]["surprise"] = {"score": rec["surprise"]["score"], "explained": explained,
                                              "learned_on": round(target - explained, 1)}
        # The day's close forecast: the formula reads the learned score; the simulated AI forecast sees part
        # of what actually drives the day (news, the 1-day chart's read of the session) plus its own noise.
        from . import forecast as fc_mod

        fc_ai = float(np.clip(0.55 * true_score / learning.POINTS_PER_EXPECTED_MOVE * em + frng.normal(0, 0.45 * em),
                              -3 * em, 3 * em))
        ai = {"direction": fc_mod.direction_of(fc_ai, em), "change_pct": round(fc_ai, 2), "close_low": None,
              "close_high": None, "prob_up": int(np.clip(50 + fc_ai / em * 18, 5, 95)),
              "confidence": "medium", "drivers": ["Simulated drivers (demo)"], "risks": ["Simulated risk (demo)"],
              "reasoning": "Demo forecast."}
        fc = fc_mod.combine(ai, fc_mod.formula_pct(overall, em), round(prev, 2), em, model)
        fc.update(made_at=rec["scanned_at"], spy_at_forecast=round(at_scan, 2), day_score=overall, ai_ok=True)
        fc["result"] = fc_mod.grade(fc, price, prev)
        fc["learned_change"] = fc_mod.learn(fc, model)
        rec["forecast"] = fc
        rec["adjustments"] = learning.learn(rec, model)
        preds.append(rec)

    # Grade each chart's score the way real ones are: the 1-day reading against that day, the 1-week
    # reading against the next 5 trading days.
    import pandas as pd

    closes = [preds[0]["outcome"]["prev_close"]] + [p["outcome"]["close"] for p in preds]
    idx = [pd.Timestamp(dates[-1]) - pd.Timedelta(days=1)] + [pd.Timestamp(p["target_date"]) for p in preds]
    spy = pd.DataFrame({"Close": closes}, index=pd.DatetimeIndex(idx))
    now = datetime.now(ET)
    for rec in preds:
        learning.grade_charts(rec, spy, now)
    return preds, model


def sample_news_watch(brief: dict) -> dict:
    """A fake quick-update result so the 'new since the scan' panel can be explored in demo mode."""
    now = datetime.now(ET)
    fresh = {
        "geopolitics": ["DEMO: Shipping insurers raise Red Sea war-risk premiums again",
                        "DEMO: Diplomats schedule new round of ceasefire talks"],
        "fed_rates": ["DEMO: Fed governor says policy is 'well positioned' ahead of CPI"],
        "earnings": ["DEMO: Chipmaker shares extend gains after guidance raise",
                     "DEMO: Analysts lift price targets on mega-cap after earnings beat",
                     "DEMO: Retailer to report after the close Thursday"],
    }
    cats = {}
    for c in CATEGORIES:
        titles = fresh.get(c.key, [])
        cats[c.key] = {"name": c.name, "count": len(titles), "items": [
            {"title": t, "source": "Demo Wire", "url": "https://example.com/demo",
             "published": (now - timedelta(minutes=9 * (i + 1))).isoformat()} for i, t in enumerate(titles)]}
    return {"checked_at": now.isoformat(), "since": brief["generated_at"],
            "total_new": sum(v["count"] for v in cats.values()), "failed_sources": 0, "categories": cats}


def sample_new_forecast(original: dict) -> dict:
    """Demo mode: what a later scan's forecast looks like below the original one."""
    made = datetime.fromisoformat(original["made_at"]) + timedelta(hours=2, minutes=30)
    pct = round(original["change_pct"] + 0.18, 2)
    prev, half = original["prev_close"], (original["range"][1] - original["range"][0]) * 0.4
    close = round(prev * (1 + pct / 100), 2)
    return {**original, "made_at": made.isoformat(), "change_pct": pct, "close": close, "direction": "up",
            "range": [round(close - half, 2), round(close + half, 2)], "prob_up": 64}
