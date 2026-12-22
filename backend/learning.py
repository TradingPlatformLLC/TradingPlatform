"""Self-calibration: track every prediction, grade it against what SPY actually did, and adjust weights.

How it works
------------
1. Every scan saves a *prediction* for a target trading day: each category's score and confidence,
   the SPY technical score, the overall score, and the VIX-implied expected move.
2. After the target day closes, the prediction is *graded*. SPY's actual close-to-close move is
   divided by the expected move (so a 1% drop on a calm day counts for more than on a wild day)
   and mapped onto the same -100..100 scale: 1 expected move = 40, 2.5 expected moves = 100.
3. The model then *learns* from the error (actual minus predicted), one small step per day:
     - each category has a separate bearish and bullish multiplier. If bearish geopolitical news
       was followed by a bigger drop than predicted, the geopolitics bearish multiplier rises, so
       similar news counts as more bearish next time. If bullish news was overrated, its bullish
       multiplier falls. The step is proportional to how much that category drove the prediction.
     - the news-versus-technicals blend shifts toward whichever side pointed the right way.
   Steps are small and capped, and multipliers drift slowly back toward 1 without evidence, so a
   single strange day can't wreck the model.
"""

from __future__ import annotations

import copy
import functools
import math
import threading
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from . import scoring, storage
from .categories import CATEGORIES, CATEGORY_BY_KEY
from .config import settings
from .market_calendar import PREMARKET_OPEN, is_trading_day, market_close
from .technicals import TECH_PARTS, label_for

ET = ZoneInfo("America/New_York")
PRED_KEY, MODEL_KEY = "predictions", "model"

LEARNING_RATE = 0.15       # share of each day's error the category multipliers try to correct
MAX_STEP = 0.12            # largest change to one multiplier from a single day
NLMS_EPS = 0.02            # keeps steps small when the news barely drove the prediction
BLEND_LEARNING_RATE = 0.15  # news vs technicals blend
SHRINK = 0.01               # per-update pull of active multipliers back toward 1.0
MULT_MIN, MULT_MAX = 0.3, 3.0
BLEND_MIN, BLEND_MAX = 0.15, 0.85
POINTS_PER_EXPECTED_MOVE = 40

# What the trader trades (gear menu) decides how a new prediction is graded:
#   0dte   - that day's open to its close (the overnight gap has already happened when a 0DTE trade opens)
#   1-2dte - the previous close to that day's close
#   weekly - the previous close to the close 5 trading days later
HORIZONS = {"0dte": {"days": 1, "start": "open"}, "1-2dte": {"days": 1, "start": "prev_close"},
            "weekly": {"days": 5, "start": "prev_close"}}
DEFAULT_HORIZON = "1-2dte"  # predictions saved before the setting existed were graded this way

# The technical part of the day score is a learned mix of the three charts' scores. It starts from a
# mix that suits the trading style and moves toward whichever chart has been the better guide.
SPANS = ("1d", "5d", "120")
SPAN_NAMES = {"1d": "1 Day", "5d": "1 Week", "120": "120 Sessions"}
MIX_START = {"0dte": {"1d": 0.5, "5d": 0.2, "120": 0.3}, "1-2dte": {"1d": 0.4, "5d": 0.3, "120": 0.3},
             "weekly": {"1d": 0.2, "5d": 0.5, "120": 0.3}}
STYLE_NAMES = {"0dte": "0DTE", "1-2dte": "1–2 DTE", "weekly": "weekly"}
MIX_LEARNING_RATE = 0.15
MIX_MIN, MIX_MAX = 0.05, 0.9


# ---------------------------------------------------------------- the saved predictions
# Scans, quick updates, grading and deleting all change the same file. They take turns (PRED_LOCK),
# and a deleted day is remembered (DELETED_KEY), so no copy loaded before the delete can bring it back.

PRED_LOCK = threading.RLock()
DELETED_KEY = "deleted_predictions"


def _one_at_a_time(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with PRED_LOCK:
            return fn(*args, **kwargs)
    return wrapper


def _when(ts: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(ts) if ts else None
    except ValueError:
        return None


def _not_deleted(preds: list[dict]) -> list[dict]:
    """Drop any prediction for a deleted day that was made before it was deleted (a new scan on that
    day, made afterwards, is kept)."""
    deleted = storage.load(DELETED_KEY, {}) or {}
    if not deleted:
        return preds
    out = []
    for p in preds:
        gone, made = _when(deleted.get(p["target_date"])), _when(p.get("scanned_at"))
        if gone and (made is None or made <= gone):
            continue
        out.append(p)
    return out


def load_preds() -> list[dict]:
    preds = _not_deleted(storage.load(PRED_KEY, []))
    for p in preds:  # grades saved before the after-scan judging get it on reading (rejudge)
        if p.get("outcome") and "judged_score" not in p["outcome"]:
            rejudge(p["outcome"], p["overall"])
    return preds


def save_preds(preds: list[dict]) -> None:
    storage.save(PRED_KEY, _not_deleted(preds))


# ---------------------------------------------------------------- model

def trade_style() -> str:
    from . import user_settings

    style = user_settings.get().get("trade_style", DEFAULT_HORIZON)
    return style if style in HORIZONS else DEFAULT_HORIZON


def default_model() -> dict:
    total = settings.weight_news + settings.weight_technicals
    return {
        "chart_mixes": {h: dict(MIX_START[h]) for h in HORIZONS},  # one learned mix per trading style
        "multipliers": {c.key: {"pos": 1.0, "neg": 1.0} for c in CATEGORIES},
        "tech_multipliers": {k: {"pos": 1.0, "neg": 1.0} for k in TECH_PARTS},
        "blend": {"news": settings.weight_news / total, "technicals": settings.weight_technicals / total},
        "updates": 0,
        "created_at": datetime.now(ET).isoformat(),
        "log": [],
    }


def load_model() -> dict:
    model = storage.load(MODEL_KEY) or default_model()
    for c in CATEGORIES:  # categories added later start neutral
        model["multipliers"].setdefault(c.key, {"pos": 1.0, "neg": 1.0})
    tm = model.setdefault("tech_multipliers", {})  # models saved before per-part learning existed
    for k in TECH_PARTS:
        tm.setdefault(k, {"pos": 1.0, "neg": 1.0})
    mixes = model.setdefault("chart_mixes", {})  # models saved before the chart mix existed
    for h in HORIZONS:
        mixes.setdefault(h, dict(MIX_START[h]))
    return model


def mix_for(model: dict, style: str | None = None) -> dict:
    """The learned chart mix for a trading style (the one picked in Settings by default)."""
    style = style if style in HORIZONS else trade_style()
    return model.setdefault("chart_mixes", {}).setdefault(style, dict(MIX_START[style]))


def mix_weights(model: dict, available, style: str | None = None) -> dict:
    """The chart mix over the charts that have a score, scaled to add up to 1."""
    mix = mix_for(model, style)
    ws = {s: mix.get(s, 0.0) for s in SPANS if s in available}
    total = sum(ws.values())
    if total <= 0:
        return {s: 1.0 / len(ws) for s in ws} if ws else {}
    return {s: w / total for s, w in ws.items()}


def chart_scores(tech_components, tech_raw, model, frame_scores=None) -> dict:
    """Each chart's technical score: 120 Sessions with the learned per-part weights, 1 Day and 1 Week plain."""
    out = {"120": tech_score(tech_components, tech_raw, model)}
    for s, v in (frame_scores or {}).items():
        if s in ("1d", "5d") and v is not None:
            out[s] = v
    return out


def mixed_tech(scores: dict, model: dict, style: str | None = None) -> float:
    w = mix_weights(model, scores, style)
    return round(max(-100.0, min(100.0, sum(scores[s] * w[s] for s in w))), 1)


def tech_score(tech_components: list[dict] | None, raw_score: float, model: dict) -> float:
    """The technical score with the learned per-part weights (the raw score if no breakdown was saved)."""
    if not tech_components:
        return raw_score
    return scoring.tech_breakdown(tech_components, model.get("tech_multipliers"))["score"]


def predict(categories: list[dict], tech_raw: float, model: dict,
            tech_components: list[dict] | None = None, frame_scores: dict | None = None,
            style: str | None = None) -> tuple[float, float]:
    """Return (news_score, overall_score) using the model's learned weights and chart mix."""
    news = scoring.news_composite(categories, model["multipliers"])
    tech = mixed_tech(chart_scores(tech_components, tech_raw, model, frame_scores), model, style)
    b = model["blend"]
    return news, scoring.overall_score(news, tech, b["news"], b["technicals"])


INDICATOR_KEYS = ("rsi14", "macd_hist", "sma20", "sma50", "sma200", "ema9", "ema21", "atr14", "vix", "vix_change_pct")


# ---------------------------------------------------------------- recording

def target_day(now: datetime) -> date:
    """The trading day a scan at `now` is predicting: today if before the close, else the next one."""
    d = now.date()
    if is_trading_day(d) and (now.hour, now.minute) < market_close(d):
        return d
    d += timedelta(days=1)
    while not is_trading_day(d):
        d += timedelta(days=1)
    return d


SESSION_OPEN = (9, 30)
SESSION_MINUTES = 390


def _session_time(day: str, hm: tuple[int, int]) -> datetime:
    return datetime.combine(date.fromisoformat(day), datetime.min.time()).replace(hour=hm[0], minute=hm[1], tzinfo=ET)


def scan_timing(rec: dict) -> dict:
    """Was the prediction made before the target day's open (a true forecast) or after it (part of
    the day was already known, so it is partly a reaction)? `session_left` is the share of the
    session still ahead at scan time."""
    try:
        scanned = datetime.fromisoformat(rec["scanned_at"]).astimezone(ET)
    except (KeyError, ValueError):
        return {"kind": "pre-open", "minutes_after_open": None, "session_left": 1.0}
    opened = _session_time(rec["target_date"], SESSION_OPEN)
    if scanned < opened:
        return {"kind": "pre-open", "minutes_after_open": None, "session_left": 1.0}
    mins = (scanned - opened).total_seconds() / 60
    ch, cm = market_close(date.fromisoformat(rec["target_date"]))  # 1:00 PM on a half day
    length = (ch * 60 + cm) - (SESSION_OPEN[0] * 60 + SESSION_OPEN[1]) or SESSION_MINUTES
    return {"kind": "after-open", "minutes_after_open": round(mins),
            "session_left": round(max(0.0, 1 - mins / length), 3)}


def _news_times(cat: dict, target_date: str) -> dict:
    times = cat.get("published_times") or [s_["published"] for s_ in cat.get("sources") or [] if s_.get("published")]
    opened = _session_time(target_date, SESSION_OPEN)
    after = sum(1 for t in times if datetime.fromisoformat(t).astimezone(ET) >= opened)
    return {"count": len(times), "after_open": after, "newest": max(times) if times else None}


def made_on_target_day(p: dict) -> bool:
    try:
        return datetime.fromisoformat(p["scanned_at"]).astimezone(ET).date().isoformat() == p["target_date"]
    except (KeyError, ValueError):
        return False


def saved_prediction(now: datetime | None = None) -> dict | None:
    """The prediction Score History holds for today (None on days the market is closed)."""
    day = (now or datetime.now(ET)).astimezone(ET).date().isoformat()
    return next((p for p in load_preds() if p["target_date"] == day), None)


def prediction_blocked(now: datetime) -> str | None:
    """Why a scan at `now` can't save a prediction, or None if it can. A prediction is only ever made
    for TODAY, and only while the market is open for it: in pre-market (from 4:00 AM New York time) or
    during the regular session, up to the close (4:00 PM, or 1:00 PM on a half day). Overnight, in the
    evening, at the weekend or on a holiday nothing is saved, and the next trading day is never predicted."""
    now = now.astimezone(ET)
    hm = (now.hour, now.minute)
    if not is_trading_day(now.date()):
        return f"the market is closed today ({now:%A %b %d}), so there is no day to predict"
    if hm < PREMARKET_OPEN:
        return ("the market is closed overnight. Predictions are saved from pre-market (4:00 AM ET) "
                "until the close")
    close = market_close(now.date())
    if hm >= close:
        return (f"the market closed at {close[0] - 12 if close[0] > 12 else close[0]}:{close[1]:02d} PM ET today. "
                "Tomorrow's prediction is made by the first full scan tomorrow, from pre-market on")
    if target_day(now) != now.date():  # can't happen given the checks above; kept as a last guard
        return "the scan's date doesn't match the day it would predict"
    return None


def drop_stand_ins(preds: list[dict]) -> list[dict]:
    """Remove ungraded predictions that weren't made on their own day (left over from when evening and
    weekend scans saved a stand-in for the next trading day)."""
    return [p for p in preds if p.get("outcome") or made_on_target_day(p)]


@_one_at_a_time
def needs_forecast(now: datetime | None = None) -> bool:
    """Would a full scan now save a new prediction (so it should make the day's forecast)?"""
    now = now or datetime.now(ET)
    if prediction_blocked(now):
        return False
    today = now.astimezone(ET).date().isoformat()
    return not any(p["target_date"] == today for p in load_preds())


def record_prediction(brief: dict, tech: dict, model: dict, now: datetime | None = None,
                      forecast: dict | None = None) -> dict:
    now = now or datetime.now(ET)
    blocked = prediction_blocked(now)
    if blocked:
        return {"saved": False, "reason": blocked}
    rec = make_prediction(brief, tech, model, now)
    if forecast:
        rec["forecast"] = forecast
    if rec["target_date"] != now.astimezone(ET).date().isoformat():
        return {"saved": False, "reason": "the scan's date doesn't match the day it would predict"}
    preds = drop_stand_ins(load_preds())
    existing = next((p for p in preds if p["target_date"] == rec["target_date"]), None)
    # One prediction per trading day: the first full scan made ON that day, before the close. Later
    # scans that day (and quick updates) only refresh the screen, so the history grades what you saw
    # when you first planned the day.
    if existing:
        filled = [] if existing.get("outcome") else _fill_missing_frames(existing, rec)
        added = False if existing.get("outcome") else add_checkpoint(existing, rec)
        if filled or added:
            save_preds(preds)
        return {**existing, "kept": True, "filled": filled, "checkpoint": added}
    preds = [p for p in preds if p is not existing]
    preds.append(rec)
    preds.sort(key=lambda p: p["target_date"])
    save_preds(preds[-500:])
    return rec


# ---------------------------------------------------------------- checkpoints (later scans of the day)
# The day's first full scan is its prediction. Every later full scan that day is saved with it as a
# checkpoint: its scores and SPY's price at that moment. At the final grade each checkpoint is graded on
# the move after it, and the learning takes a smaller step from it (CHECKPOINT_WEIGHT, shared by the
# day's checkpoints), so news that broke at 11 AM is matched with what SPY did after 11 AM.

CHECKPOINT_GAP = timedelta(minutes=20)  # scans closer together than this are one checkpoint
CHECKPOINT_WEIGHT = 0.75                # all of a day's checkpoints together, as a share of one day's step
CHECKPOINT_MAX_STEP = 0.25              # one checkpoint at most, as a share of one day's step
MAX_CHECKPOINTS = 16


def _checkpoint(rec: dict) -> dict:
    """The parts of a scan's prediction that grading and learning need (make_prediction's record)."""
    keep = ("target_date", "scanned_at", "horizon", "news_score", "tech_score", "tech_raw", "tech_mix_score",
            "chart_mix", "overall", "label", "spy_at_scan", "expected_move_pct", "timing")
    cp = {k: rec.get(k) for k in keep}
    cp["categories"] = [{k: c[k] for k in ("key", "score", "confidence", "headline", "mode", "quiet") if k in c}
                        for c in rec["categories"]]
    cp["tech_components"] = [{"key": c.get("key"), "name": c["name"], "score": c["score"], "weight": c["weight"]}
                             for c in rec.get("tech_components") or []]
    cp["tech_frames"] = {sp: {"score": f["score"]} for sp, f in (rec.get("tech_frames") or {}).items() if f}
    cp["checkpoint"] = True
    cp["outcome"] = None
    return cp


def add_checkpoint(day: dict, later: dict) -> bool:
    """Save a later scan of the day as a checkpoint (not within CHECKPOINT_GAP of the last one)."""
    cps = day.setdefault("checkpoints", [])
    last = cps[-1]["scanned_at"] if cps else day["scanned_at"]
    if datetime.fromisoformat(later["scanned_at"]) - datetime.fromisoformat(last) < CHECKPOINT_GAP \
            or len(cps) >= MAX_CHECKPOINTS:
        return False
    cps.append({**_checkpoint(later), "horizon": day.get("horizon") or later.get("horizon")})
    return True


def checkpoint_scale(day: dict) -> float:
    n = len(day.get("checkpoints") or [])
    return round(min(CHECKPOINT_MAX_STEP, CHECKPOINT_WEIGHT / n), 4) if n else 0.0


def grade_checkpoints(day: dict, spy: pd.DataFrame, model: dict | None, now: datetime | None = None) -> int:
    """Grade the day's checkpoints on the move after each (and learn from them, if `model` is given)."""
    n = 0
    scale = checkpoint_scale(day)
    for cp in day.get("checkpoints") or []:
        if cp.get("outcome"):
            continue
        out = grade(cp, spy, now)
        if out is None:
            continue
        cp["outcome"] = out
        if model is not None:
            cp["adjustments"] = learn(cp, model, scale)
            cp["learned"] = True
        n += 1
    return n


def _fill_missing_frames(kept: dict, later: dict) -> list[str]:
    """A chart score the day's first scan couldn't save (e.g. Yahoo sent no 1-minute data) is filled
    in by the next scan that gets it. The rest of the prediction stays as it was. A score added after
    the open saw part of the day already, so it is shown but not graded or learned from."""
    frames = kept.setdefault("tech_frames", {})
    added = []
    for span in ("1d", "5d"):
        f = (later.get("tech_frames") or {}).get(span)
        if frames.get(span) or not f:
            continue
        frames[span] = {**f, "added_at": later["scanned_at"],
                        "added_after_open": scan_timing(later)["kind"] == "after-open"}
        (kept.get("tech_frames_missing") or {}).pop(span, None)
        added.append(span)
    return added


def _usable_frame(f: dict | None) -> bool:
    """A chart score that can be graded and learned from (not one filled in after the open)."""
    return bool(f) and not f.get("added_after_open")


def _frame_record(f: dict) -> dict:
    return {"score": f["score"], "label": f.get("label"), "trend": f.get("trend"), "price": f.get("price"),
            "as_of": f.get("as_of"),
            "components": [{"key": c.get("key"), "name": c["name"], "score": c["score"], "weight": c["weight"],
                            "detail": c.get("detail", ""), "reasons": c.get("reasons", [])} for c in f["components"]],
            "indicators": {k: (f.get("indicators") or {}).get(k) for k in INDICATOR_KEYS}}


VOL_KEYS = ("vix", "vix9d", "vix3m", "vvix", "rv10", "rv20", "iv_rv_spread", "premium", "vix_rank", "term_ratio", "term")
POSITIONING_KEYS = ("net_gex_bn", "regime", "flip", "above_flip", "call_wall", "put_wall", "magnet", "max_pain",
                    "pcr_oi", "pcr_volume", "skew")
STRADDLE_KEYS = ("expiry", "strike", "price", "move_pct", "range", "vix_move", "ratio", "priced_by")


def make_prediction(brief: dict, tech: dict, model: dict, now: datetime) -> dict:
    """A scan's prediction record (not saved)."""
    comps = [{"key": c.get("key") or c["name"], "name": c["name"], "score": c["score"], "weight": c["weight"],
              "detail": c.get("detail", ""), "reasons": c.get("reasons", [])} for c in tech.get("components", [])]
    frames = {s: f["score"] for s, f in (tech.get("frames") or {}).items() if f}
    news, overall = predict(brief["categories"], tech["score"], model, comps, frames)
    scores = chart_scores(comps, tech["score"], model, frames)
    vix = tech.get("indicators", {}).get("vix")
    rec = {
        "target_date": target_day(now).isoformat(),
        "scanned_at": now.isoformat(),
        "categories": [{"key": c["key"], "score": c["score"], "confidence": c["confidence"],
                        "headline": c.get("headline", ""),
                        "news_times": _news_times(c, target_day(now).isoformat()),
                        **({"mode": c["mode"]} if c.get("mode") else {}),  # release / off_day / quiet (catalyst_schedule.py)
                        **({"quiet": True} if c.get("quiet") else {})} for c in brief["categories"]],
        "news_score": news,
        "tech_score": tech_score(comps, tech["score"], model),  # with learned weights, as used in the prediction
        "tech_raw": tech["score"],
        "tech_components": comps,
        "tech_indicators": {k: tech.get("indicators", {}).get(k) for k in INDICATOR_KEYS},
        "tech_trend": tech.get("trend"),
        # The 1-day and 1-week charts' own breakdowns at scan time.
        "tech_frames": {span: _frame_record(f) for span, f in (tech.get("frames") or {}).items() if f},
        "tech_frames_missing": dict(tech.get("frames_missing") or {}),  # why a chart score wasn't saved
        # The technical score the prediction used: the learned mix of the three charts.
        "tech_mix_score": mixed_tech(scores, model),
        "chart_mix": {s: round(w, 4) for s, w in mix_weights(model, scores).items()},
        "horizon": trade_style(),
        "overall": overall,
        "label": label_for(overall),
        "spy_at_scan": tech.get("price"),
        "expected_move_pct": round(vix / math.sqrt(252), 3) if vix else None,
        # Kept for reference (not used in the score or grading): the volatility regime and the market's
        # own expected move at scan time, so it can later be seen which regimes the scores work in.
        "vol_regime": {k: (tech.get("vol_regime") or {}).get(k) for k in VOL_KEYS} if tech.get("vol_regime") else None,
        "straddle": {k: (tech.get("straddle") or {}).get(k) for k in STRADDLE_KEYS} if tech.get("straddle") else None,
        "positioning": {k: tech["positioning"].get(k) for k in POSITIONING_KEYS} if tech.get("positioning") else None,
        "outcome": None,
        "learned": False,
    }
    rec["timing"] = scan_timing(rec)
    return rec


# ---------------------------------------------------------------- grading

def actual_score(return_pct: float, expected_move_pct: float | None) -> float:
    em = expected_move_pct or 1.0  # fall back to "1% = one expected move"
    return round(max(-100.0, min(100.0, return_pct / em * POINTS_PER_EXPECTED_MOVE)), 1)


def horizon_of(rec: dict) -> str:
    h = rec.get("horizon")
    return h if h in HORIZONS else DEFAULT_HORIZON


def grade(rec: dict, spy: pd.DataFrame, now: datetime | None = None) -> dict | None:
    """The outcome, once the prediction's whole horizon has finished (else None)."""
    h = HORIZONS[horizon_of(rec)]
    closes = spy["Close"]
    idx = [d.date().isoformat() for d in closes.index]
    if rec["target_date"] not in idx:
        return None
    i = idx.index(rec["target_date"])
    end = i + h["days"] - 1
    if i == 0 or end >= len(idx):
        return None
    if now is not None and not _day_complete(idx[end], now):
        return None
    start = float(spy["Open"].iloc[i]) if h["start"] == "open" else float(closes.iloc[i - 1])
    return _outcome(rec, float(closes.iloc[end]), start, idx[end])


def _outcome(rec: dict, close: float, start: float, end_date: str | None = None) -> dict:
    hz = horizon_of(rec)
    h = HORIZONS[hz]
    ret = (close / start - 1) * 100
    em = (rec.get("expected_move_pct") or 1.0) * math.sqrt(h["days"])  # a week's normal move is ~sqrt(5) days'
    act = actual_score(ret, em)
    # "prev_close" holds the starting price (the open for 0DTE), kept under that name for older screens.
    out = {"close": round(close, 2), "prev_close": round(start, 2), "return_pct": round(ret, 2),
           "actual_score": act, "actual_label": label_for(act),
           "horizon": hz, "start": h["start"], "days": h["days"], "end_date": end_date or rec["target_date"]}
    after = _after_scan(rec, close, start)
    if after:
        out["after_scan"] = after
    rejudge(out, rec["overall"])
    target = (after or out)["actual_score"]
    explained = surprise_explained(rec, rec["overall"], target)
    if explained:
        out["surprise"] = {"score": rec["surprise"]["score"], "explained": explained,
                           "learned_on": round(target - explained, 1)}
    return out


def _after_scan(rec: dict, close: float, start: float) -> dict | None:
    """The part of the move that was still unknown when the prediction was made: from SPY's price at
    the scan to the end of the window. A scan before the open sees the overnight move in the
    pre-market price; a scan during the session sees the morning. That part was a reaction, not a
    prediction, so the learning and the input report judge the prediction on what came after it."""
    at_scan = rec.get("spy_at_scan")
    if not at_scan:
        return None
    t = scan_timing(rec)
    h = HORIZONS[horizon_of(rec)]
    # 0DTE from before the open: the trade starts at the open, so the open is the starting point.
    base = start if (h["start"] == "open" and t["kind"] == "pre-open") else float(at_scan)
    left = (h["days"] - 1) + t["session_left"]
    em = (rec.get("expected_move_pct") or 1.0) * math.sqrt(max(left, 0.1))
    ret = (close / base - 1) * 100
    return {"from": round(base, 2), "return_pct": round(ret, 2), "actual_score": actual_score(ret, em),
            "known_pct": round((base / start - 1) * 100, 2), "session_left": t["session_left"]}


def rejudge(out: dict, pred: float) -> dict:
    """Right or wrong, and the error: judged on the move still to come at the scan (the after-scan
    move), like the learning and the input report, not on the whole day. A scan made after SPY had
    already gapped or moved shouldn't get credit for calling a move it could already see.
    `actual_score` / `return_pct` stay the whole window's (the "SPY move" column); `judged_score` /
    `judged_pct` are what the prediction is graded on. Works on outcomes saved before this existed."""
    a = out.get("after_scan")
    js, jr = (a["actual_score"], a["return_pct"]) if a else (out["actual_score"], out["return_pct"])
    out.update(judged_score=js, judged_pct=jr, judged_label=label_for(js), error=round(js - pred, 1),
               direction_hit=_hit(pred, js, jr))
    return out


def judged_move(rec: dict) -> tuple[float, float] | None:
    """(actual score, return %) the prediction is judged on: the move after the scan when known."""
    oc = rec.get("outcome")
    if not oc:
        return None
    a = oc.get("after_scan")
    return (a["actual_score"], a["return_pct"]) if a else (oc["actual_score"], oc["return_pct"])


def preview(rec: dict, spy: pd.DataFrame, quote: dict | None, model: dict, now: datetime | None = None) -> dict | None:
    """For a day still waiting for the close: the grade it would get, and what the model would learn,
    if SPY closed at the latest price. Nothing is saved; the real grade comes after 4:15 PM ET."""
    now = now or datetime.now(ET)
    h = HORIZONS[horizon_of(rec)]
    day = pd.Timestamp(rec["target_date"])
    before = spy[spy.index < day]
    if before.empty:
        return None
    prev = float(before["Close"].iloc[-1])
    qtime = datetime.fromisoformat(quote["time"]) if quote and quote.get("time") else None
    today = now.date().isoformat()
    after = spy[(spy.index >= day) & (spy.index <= pd.Timestamp(today))]
    if h["start"] == "open":  # 0DTE: from that day's open, so nothing to show before the open
        if day not in spy.index:
            return None
        start, price, source = float(spy.loc[day, "Open"]), float(spy.loc[day, "Close"]), "regular"
    elif len(after):
        start, price, source = prev, float(after["Close"].iloc[-1]), "regular"
    elif qtime and qtime.date().isoformat() == rec["target_date"] and quote.get("session") == "pre-market":
        start, price, source = prev, float(quote["price"]), "pre-market"
    else:
        return None  # the day hasn't started trading yet
    if source == "regular" and after.index[-1].date().isoformat() == today and \
            (now.hour, now.minute) >= market_close(now.date()):
        source = "closed"  # today's close, official once Yahoo settles it at 4:15 PM ET
    out = _outcome(rec, price, start, after.index[-1].date().isoformat() if len(after) else rec["target_date"])
    if h["days"] > 1:
        out["days_done"] = len(after)
    trial = copy.deepcopy(model)
    changes = learn({**rec, "outcome": out}, trial)
    as_of = qtime.isoformat() if qtime and qtime.date().isoformat() == rec["target_date"] else now.isoformat()
    return {**out, "price": out["close"], "source": source, "as_of": as_of, "adjustments": changes}


# Each chart's technical score is also graded on its own, against the move it is really about:
# the 1-day and daily (120-session) readings against that day's close, the 1-week reading against
# the next 5 trading days (so its grade arrives a week later). These grades don't feed the learning.
CHART_HORIZONS = {"1d": 1, "5d": 5, "120": 1}


def chart_score(rec: dict, span: str) -> float | None:
    if span == "120":
        return rec.get("tech_score")
    f = (rec.get("tech_frames") or {}).get(span)
    return f["score"] if _usable_frame(f) else None


def _hit(pred: float, act: float, ret: float) -> bool:
    return abs(act) < 20 if abs(pred) < 20 else (pred > 0) == (ret > 0)


def grade_charts(rec: dict, spy: pd.DataFrame, now: datetime) -> bool:
    """Fill in rec["chart_grades"] for every chart score whose horizon has finished. Returns True if
    anything new was graded."""
    grades = rec.setdefault("chart_grades", {})
    if any("from" not in g for g in grades.values()):  # graded from the previous close before: grade again
        grades.clear()
        changed_old = True
    else:
        changed_old = False
    idx = [d.date().isoformat() for d in spy.index]
    if rec["target_date"] not in idx:
        return changed_old
    i = idx.index(rec["target_date"])
    if i == 0:
        return changed_old
    changed = changed_old
    for span, days in CHART_HORIZONS.items():
        score = chart_score(rec, span)
        if span in grades or score is None or i + days - 1 >= len(idx):
            continue
        end = idx[i + days - 1]
        if not _day_complete(end, now):
            continue
        close = float(spy["Close"].iloc[i + days - 1])
        # From SPY's price at the scan, like the day's own grade: the chart already saw the move before it.
        base = float(rec.get("spy_at_scan") or spy["Close"].iloc[i - 1])
        ret = (close / base - 1) * 100
        left = (days - 1) + scan_timing(rec)["session_left"]  # a week's normal move is ~sqrt(5) days'
        em = (rec.get("expected_move_pct") or 1.0) * math.sqrt(max(left, 0.1))
        act = round(max(-100.0, min(100.0, ret / em * POINTS_PER_EXPECTED_MOVE)), 1)
        grades[span] = {"score": score, "days": days, "end_date": end, "from": round(base, 2), "return_pct": round(ret, 2),
                        "actual_score": act, "error": round(act - score, 1), "hit": _hit(score, act, ret)}
        changed = True
    return changed


def chart_stats(preds: list[dict]) -> dict:
    out = {}
    for span, days in CHART_HORIZONS.items():
        rows = [p["chart_grades"][span] for p in preds if span in (p.get("chart_grades") or {})]
        waiting = sum(1 for p in preds if chart_score(p, span) is not None and span not in (p.get("chart_grades") or {}))
        hits = sum(1 for g in rows if g["hit"])
        last = rows[-20:]
        out[span] = {"days": days, "count": len(rows), "pending": waiting, "hits": hits,
                     "hit_rate": round(hits / len(rows) * 100, 1) if rows else None,
                     "mean_abs_error": round(sum(abs(g["error"]) for g in rows) / len(rows), 1) if rows else None,
                     "last20_hit_rate": round(sum(1 for g in last if g["hit"]) / len(last) * 100, 1) if last else None}
    return out


EARLY_GRADE_KEY = "early_grade"
EARLIEST_GRADE = timedelta(minutes=15)  # Yahoo's daily bar holds the official close from about then


def _close_at(d: date) -> datetime:
    h, m = market_close(d)
    return datetime.combine(d, datetime.min.time()).replace(hour=h, minute=m, tzinfo=ET)


def grade_time(d: date) -> datetime:
    """When the day's prediction gets its final grade: the chosen number of minutes (Settings, "Final
    grade") after that day's close, 4:00 PM or 1:00 PM on a half day, New York time. A full scan run
    after the close moves it earlier (request_early_grade), but never before 15 minutes after the close."""
    from . import user_settings

    after = int(user_settings.get().get("grade_after_close_minutes", 15))
    normal = _close_at(d) + timedelta(minutes=after)
    early = storage.load(EARLY_GRADE_KEY) or {}
    if early.get("date") == d.isoformat():
        return min(normal, datetime.fromisoformat(early["at"]))
    return normal


def request_early_grade(now: datetime | None = None) -> datetime | None:
    """A full scan after the close: today's final grade happens now, instead of at the time in
    Settings (or at the earliest moment the official close is known). Returns when it can run, or None
    when it doesn't apply (not a trading day, the market hasn't closed)."""
    now = (now or datetime.now(ET)).astimezone(ET)
    d = now.date()
    if not is_trading_day(d) or now < _close_at(d):
        return None
    at = max(now, _close_at(d) + EARLIEST_GRADE)
    storage.save(EARLY_GRADE_KEY, {"date": d.isoformat(), "at": at.isoformat()})
    return at


def final_grade_waiting(now: datetime | None = None) -> bool:
    """Is there a finished day still waiting for its final grade (or its late news to be scored)?"""
    now = now or datetime.now(ET)
    return any(not p.get("outcome") and _day_complete(p["target_date"], now) for p in load_preds()) \
        or bool(surprise_due(now))


def final_grade_pending(now: datetime | None = None) -> bool:
    """After the close: does a day (today included, as soon as it has closed) still need its final
    grade? Unlike final_grade_waiting, today counts from the close, not from the grade time, because a
    full scan after the close is what brings the grade forward."""
    now = (now or datetime.now(ET)).astimezone(ET)
    today = now.date()

    def closed(p):
        d = date.fromisoformat(p["target_date"])
        return d < today or (d == today and now >= _close_at(d))
    return any(not p.get("outcome") and closed(p) for p in load_preds()) or bool(surprise_due(now))


def _next_grade_time(now: datetime | None = None) -> datetime:
    """The next final grade: today's if it hasn't passed (on a trading day), else the next trading day's."""
    now = (now or datetime.now(ET)).astimezone(ET)
    d = now.date()
    while not is_trading_day(d) or grade_time(d) <= now:
        d += timedelta(days=1)
    return grade_time(d)


# ---------------------------------------------------------------- surprise news
# Big news that breaks after the scan (a war announced at noon) can move SPY in a way the morning
# prediction had no way to see. The day still counts as a miss on the scoreboard, but the learning
# takes out the part of the move that late news explains, so it doesn't punish the morning inputs for it.
SURPRISE_MIN = 20       # late news scoring weaker than this explains nothing
SURPRISE_GRACE = timedelta(days=1)  # if the late-news check never ran, grade anyway after this long


def needs_surprise_check(rec: dict) -> bool:
    """Late headlines are logged and haven't been scored yet."""
    return bool(rec.get("later_news")) and "surprise" not in rec and not rec.get("outcome")


def surprise_due(now: datetime | None = None) -> list[dict]:
    """Predictions whose first day has closed and whose late headlines still need scoring."""
    now = now or datetime.now(ET)
    return [p for p in load_preds() if needs_surprise_check(p)
            and now >= grade_time(date.fromisoformat(p["target_date"]))]


@_one_at_a_time
def save_review(target_date: str, review: dict) -> bool:
    """Keep the after-the-close explanation of why the day's call was right or wrong (day_review.py)."""
    preds = load_preds()
    rec = next((p for p in preds if p["target_date"] == target_date), None)
    if not rec:
        return False
    rec["review"] = review
    save_preds(preds)
    return True


@_one_at_a_time
def save_surprise(target_date: str, surprise: dict) -> bool:
    preds = load_preds()
    rec = next((p for p in preds if p["target_date"] == target_date), None)
    if not rec or rec.get("outcome"):
        return False
    rec["surprise"] = surprise
    save_preds(preds)
    return True


def surprise_explained(rec: dict, pred: float, target: float) -> float:
    """How much of the miss the late news explains, on the same -100..100 scale as the actual score.
    It only ever shrinks the miss: it counts only when the late news points the way SPY moved past the
    prediction, and never more than the miss itself, so a surprise can't make the lesson bigger."""
    s = rec.get("surprise") or {}
    score = s.get("score")
    if s.get("status") != "scored" or score is None or abs(score) < SURPRISE_MIN:
        return 0.0
    err = target - pred
    if err == 0 or (score > 0) != (err > 0):
        return 0.0
    return round(math.copysign(min(abs(score), abs(err)), err), 1)


def is_surprise_day(rec: dict) -> bool:
    return abs(((rec.get("outcome") or {}).get("surprise") or {}).get("explained", 0)) >= SURPRISE_MIN


def _day_complete(target: str, now: datetime) -> bool:
    d = date.fromisoformat(target)
    today = now.astimezone(ET).date()
    return d < today or (d == today and now >= grade_time(d))


# ---------------------------------------------------------------- learning

def learn(rec: dict, model: dict, scale: float = 1.0) -> list[dict]:
    """One learning step from a graded prediction. Mutates `model`; returns the changes made.
    `scale` < 1 takes a smaller step: a checkpoint (a later scan of the day) counts for less than the
    day's own prediction, since the day's checkpoints overlap and share one market mood."""
    out = rec["outcome"]
    comps = rec.get("tech_components") or []
    raw_tech = rec.get("tech_raw", rec["tech_score"])
    frames = {s: f["score"] for s, f in (rec.get("tech_frames") or {}).items() if _usable_frame(f)}
    style = horizon_of(rec)  # the chart mix learned for the way this prediction was graded
    news, pred = predict(rec["categories"], raw_tech, model, comps, frames, style)  # what today's model would say
    scores = chart_scores(comps, raw_tech, model, frames)
    tech = mixed_tech(scores, model, style)
    target = (out.get("after_scan") or out)["actual_score"]  # what was still unknown at the scan
    explained = surprise_explained(rec, pred, target)  # big news after the scan: not the morning's fault
    target = round(target - explained, 1)
    err = target - pred
    e = err / 100.0 * scale
    max_step, shrink = MAX_STEP * scale, SHRINK * scale
    breakdown = scoring.news_breakdown(rec["categories"], model["multipliers"])
    damp = 0.75 if scoring.is_divergent(news, tech) else 1.0
    blend = model["blend"]
    changes = []

    # Gradient of the prediction with respect to each active multiplier (score on a -1..1 scale times
    # how much that category drove the composite). Steps are normalized (NLMS) so each graded day
    # closes a fixed share of the error, split among the categories in proportion to their influence.
    grads = {}
    for c in rec["categories"]:
        if c["score"] != 0:
            side = "pos" if c["score"] > 0 else "neg"
            grads[(c["key"], side)] = (c["score"] / 100.0) * breakdown["shares"].get(c["key"], 0) * blend["news"] * damp
    # Technical parts take part in the same step: each one's pull on the prediction is its score times
    # its weight in the technical score times the technicals' share of the blend.
    tbreak = scoring.tech_breakdown(comps, model["tech_multipliers"]) if comps else None
    tgrads = {}
    for c in comps:
        if c["score"] != 0 and c["weight"] > 0 and c["key"] in model["tech_multipliers"]:
            side = "pos" if c["score"] > 0 else "neg"
            # (Not scaled by the 120 Sessions share of the chart mix: the parts keep learning at full speed
            # even when the mix leans on the intraday charts.)
            tgrads[(c["key"], side)] = (c["score"] / 100.0) * tbreak["weights"][c["key"]] * blend["technicals"] * damp
    norm = NLMS_EPS + sum(g * g for g in grads.values()) + sum(g * g for g in tgrads.values())
    for c in rec["categories"]:
        if c["score"] == 0:
            continue
        side = "pos" if c["score"] > 0 else "neg"
        m = model["multipliers"][c["key"]]
        old = m[side]
        step = LEARNING_RATE * e * grads[(c["key"], side)] / norm
        step = max(-max_step, min(max_step, step))
        new = old + step
        new -= shrink * (new - 1.0)  # gentle pull back toward 1 so old lessons fade without new evidence
        new = round(max(MULT_MIN, min(MULT_MAX, new)), 4)
        m[side] = new
        if abs(new - old) >= 0.01:  # log only changes worth reading about
            name = CATEGORY_BY_KEY[c["key"]].name if c["key"] in CATEGORY_BY_KEY else c["key"]
            direction = "bearish" if side == "neg" else "bullish"
            stronger = new > old
            changes.append({
                "key": c["key"], "side": side, "old": round(old, 3), "new": round(new, 3),
                "text": f"{name}: {direction} multiplier {old:.2f} → {new:.2f}. It scored {c['score']:+d} and "
                        f"SPY's day was {'more' if stronger else 'less'} {direction} than predicted "
                        f"(predicted {pred:+.0f}, actual {target:+.0f}), so similar news will "
                        f"count {'more' if stronger else 'less'} next time.",
            })

    for (key, side), g in tgrads.items():
        m = model["tech_multipliers"][key]
        old = m[side]
        step = max(-max_step, min(max_step, LEARNING_RATE * e * g / norm))
        new = old + step
        new -= shrink * (new - 1.0)
        new = round(max(MULT_MIN, min(MULT_MAX, new)), 4)
        m[side] = new
        if abs(new - old) >= 0.01:
            score = next(c["score"] for c in comps if c["key"] == key)
            direction = "bearish" if side == "neg" else "bullish"
            stronger = new > old
            changes.append({
                "key": f"tech:{key}", "side": side, "old": round(old, 3), "new": round(new, 3),
                "text": f"Chart – {TECH_PARTS.get(key, key)}: {direction} multiplier {old:.2f} → {new:.2f}. It read "
                        f"{score:+.0f} and SPY's day was {'more' if stronger else 'less'} {direction} than predicted "
                        f"(predicted {pred:+.0f}, actual {target:+.0f}), so this chart signal will "
                        f"count {'more' if stronger else 'less'} next time.",
            })

    # The chart mix: move weight toward the charts that pointed the right way (only when there's a choice).
    if len(scores) >= 2:
        mix = mix_for(model, style)
        before = {s: mix.get(s, 0.0) for s in scores}
        pool = sum(before.values()) or 1.0
        raw = {s: max(0.02, before[s] / pool + MIX_LEARNING_RATE * e * (scores[s] / 100.0)) for s in scores}
        total = sum(raw.values())
        new = {s: min(MIX_MAX, max(MIX_MIN, raw[s] / total)) for s in scores}
        total = sum(new.values())
        new = {s: new[s] / total * pool for s in scores}  # charts without a score keep their share
        moved = max(abs(new[s] - before[s]) for s in scores)
        if moved >= 0.001:
            for s_ in scores:
                mix[s_] = round(new[s_], 4)
            best = max(scores, key=lambda s_: new[s_] - before[s_])
            changes.append({
                "key": "chart_mix", "side": best, "style": style, "old": round(before[best], 3), "new": round(new[best], 3),
                "text": f"Chart mix for {STYLE_NAMES[style]}: " + ", ".join(f"{SPAN_NAMES[s_]} {before[s_] * 100:.0f}% → {new[s_] * 100:.0f}%"
                                                   for s_ in SPANS if s_ in scores)
                        + f" (the {SPAN_NAMES[best]} chart was the better guide this time).",
            })

    # news vs technicals: move weight toward whichever pointed the right way
    raw_n = blend["news"] + BLEND_LEARNING_RATE * e * (news / 100.0)
    raw_t = blend["technicals"] + BLEND_LEARNING_RATE * e * (tech / 100.0)
    raw_n, raw_t = max(0.05, raw_n), max(0.05, raw_t)
    new_news = max(BLEND_MIN, min(BLEND_MAX, raw_n / (raw_n + raw_t)))
    if abs(new_news - blend["news"]) >= 0.001:
        changes.append({"key": "blend", "side": "news", "old": round(blend["news"], 3), "new": round(new_news, 3),
                        "text": f"News vs technicals blend: news {blend['news'] * 100:.0f}% → {new_news * 100:.0f}% "
                                f"({'news' if new_news > blend['news'] else 'the chart'} was the better guide this time)."})
        blend["news"], blend["technicals"] = round(new_news, 4), round(1 - new_news, 4)

    after = out.get("after_scan")
    if after and (abs(after["known_pct"]) >= 0.1 or after["session_left"] < 1):
        t = scan_timing(rec)
        when = (f"{t['minutes_after_open']} minutes after the open" if t["kind"] == "after-open"
                else "before the open")
        changes.insert(0, {"key": "timing", "side": t["kind"], "old": None, "new": None,
                           "text": f"Made {when}: SPY had already moved {after['known_pct']:+.2f}% by then, so this "
                                   f"was judged on the {after['return_pct']:+.2f}% that came after the scan "
                                   f"(actual {target:+.0f}), not on the whole move."})

    if explained:
        sc = rec["surprise"]
        changes.insert(0, {"key": "surprise", "side": "neg" if explained < 0 else "pos", "old": None, "new": None,
                           "text": f"Surprise day: news after the scan scored {sc['score']:+.0f}"
                                   + (f" ({sc['headline']})" if sc.get("headline") else "")
                                   + f". It explains {explained:+.0f} of the move, so the model learned from "
                                     f"{target:+.0f} instead of {target + explained:+.0f}; the morning inputs "
                                     "aren't blamed for news they couldn't see."})

    if rec.get("checkpoint"):
        when = datetime.fromisoformat(rec["scanned_at"]).astimezone(ET)
        changes.insert(0, {"key": "checkpoint", "side": "", "old": None, "new": None,
                           "text": f"Checkpoint at {when.strftime('%I:%M %p').lstrip('0')} ET (a later scan that day): "
                                   f"learned at {scale * 100:.0f}% of a day's step, on the move after it."})
    else:
        model["updates"] = model.get("updates", 0) + 1
    model["log"] = (model.get("log", []) + [{
        "target_date": rec["target_date"], "predicted": pred, "actual": target,
        "return_pct": (after or out)["return_pct"], "changes": changes,
        **({"checkpoint": rec["scanned_at"]} if rec.get("checkpoint") else {}),
    }])[-300:]
    return changes


def _waiting_for_surprise(rec: dict, now: datetime) -> bool:
    """Hold the grade until the final grade has scored the late headlines (or a day has passed)."""
    return needs_surprise_check(rec) and now < grade_time(date.fromisoformat(rec["target_date"])) + SURPRISE_GRACE


def grade_forecasts(preds: list[dict], spy: pd.DataFrame, now: datetime, model: dict) -> int:
    """Grade each finished day's close forecast against the real close, and learn the AI/formula blend."""
    from . import forecast as fc_mod

    n = 0
    for p in sorted(preds, key=lambda x: x["target_date"]):
        fc = p.get("forecast")
        if not fc or fc.get("result") or not _day_complete(p["target_date"], now):
            continue
        day = pd.Timestamp(p["target_date"])
        if day not in spy.index:
            continue
        i = spy.index.get_loc(day)
        prev = float(spy["Close"].iloc[i - 1]) if i > 0 else None
        fc["result"] = fc_mod.grade(fc, float(spy["Close"].iloc[i]), prev)
        fc["learned_change"] = fc_mod.learn(fc, model)
        n += 1
    return n


@_one_at_a_time
def update(spy: pd.DataFrame, data_is_real: bool, now: datetime | None = None) -> int:
    """Grade every finished prediction and learn from each new one, oldest first. Returns how many."""
    if not data_is_real:
        return 0  # never grade against sample data
    now = now or datetime.now(ET)
    stored = load_preds()
    preds = drop_stand_ins(stored)
    # Chart grades (including the 1-week ones that finish days after the day itself was graded).
    charts_changed = len(preds) != len(stored)
    for p in preds:
        if p.get("outcome") or _day_complete(p["target_date"], now):
            charts_changed |= grade_charts(p, spy, now)
    pending = [p for p in preds if not p["outcome"] and _day_complete(p["target_date"], now)
               and not _waiting_for_surprise(p, now)]
    model = load_model()
    forecasts = grade_forecasts(preds, spy, now, model)  # the day's close forecast, graded at that day's close
    if forecasts:
        storage.save(MODEL_KEY, model)
    if not pending:
        if charts_changed or forecasts:
            save_preds(preds)
        return 0
    n = 0
    for rec in sorted(pending, key=lambda p: p["target_date"]):
        outcome = grade(rec, spy, now)
        if outcome is None:
            continue
        rec["outcome"] = outcome
        rec["component_grades"] = component_grades(rec)
        rec["adjustments"] = learn(rec, model)
        rec["learned"] = True
        grade_checkpoints(rec, spy, model, now)  # then the day's later scans, smaller steps
        n += 1
    if n:
        storage.save(MODEL_KEY, model)
    if n or charts_changed:
        save_preds(preds)
    return n


@_one_at_a_time
def reset() -> dict:
    model = default_model()
    model["reset_at"] = model["created_at"]  # a rebuild after a deletion only replays days after this
    storage.save(MODEL_KEY, model)
    return model


def rebuild_model(preds: list[dict]) -> dict:
    """The learned model as if only these graded predictions had happened: start fresh and replay
    the learning, oldest first (days before a "Reset learning" stay forgotten)."""
    old = load_model()
    model = default_model()
    if old.get("reset_at"):
        model["reset_at"] = model["created_at"] = old["reset_at"]
    since = (old.get("reset_at") or "")[:10]
    from . import forecast as fc_mod

    for rec in sorted((p for p in preds if p.get("outcome") and p.get("learned")), key=lambda p: p["target_date"]):
        if since and rec["target_date"] <= since:
            continue
        learn(rec, model)
        for cp in rec.get("checkpoints") or []:
            if cp.get("outcome") and cp.get("learned"):
                learn(cp, model, checkpoint_scale(rec))
    for rec in sorted((p for p in preds if (p.get("forecast") or {}).get("result")), key=lambda p: p["target_date"]):
        if not (since and rec["target_date"] <= since):
            fc_mod.learn(rec["forecast"], model)
    return model


@_one_at_a_time
def delete_prediction(target_date: str, now: datetime | None = None) -> dict:
    """Remove one day's prediction everywhere: the history (and the table, chart and stats built from
    it) and the learning log. If it had already been graded and learned from, the learned weights are
    rebuilt without it, as if that day never happened."""
    preds = load_preds()
    gone = [p for p in preds if p["target_date"] == target_date]
    if not gone:
        raise KeyError(target_date)
    deleted = storage.load(DELETED_KEY, {}) or {}
    deleted[target_date] = (now or datetime.now(ET)).isoformat()
    storage.save(DELETED_KEY, deleted)
    keep = [p for p in preds if p["target_date"] != target_date]
    save_preds(keep)
    relearned = any(p.get("learned") and p.get("outcome") for p in gone)
    model, warning = None, None
    if relearned:
        try:
            model = rebuild_model(keep)
        except Exception as exc:  # the day is still deleted; the weights just aren't rebuilt
            import logging

            logging.getLogger(__name__).exception("rebuilding the learning after deleting %s failed", target_date)
            warning = f"the prediction was deleted, but the learning couldn't be rebuilt ({type(exc).__name__})"
            relearned = False
    model = model or load_model()
    model["log"] = [e for e in model.get("log", []) if e.get("target_date") != target_date]
    storage.save(MODEL_KEY, model)
    out = {"deleted": target_date, "relearned": relearned}
    if warning:
        out["warning"] = warning
    return out


# ---------------------------------------------------------------- reporting

# ---------------------------------------------------------------- which inputs predict SPY

SIDE_MIN = 20          # an input "took a side" when its score is at least this far from zero
MIN_SIDES = 10         # days an input must take a side before it gets a verdict


def input_scores(rec: dict) -> list[tuple[str, str, str, float]]:
    """Every input that went into a prediction: (key, name, group, score)."""
    out = [(f"cat:{c['key']}", CATEGORY_BY_KEY[c["key"]].name if c["key"] in CATEGORY_BY_KEY else c["key"],
            "news", c["score"]) for c in rec.get("categories", [])]
    out.append(("news", "News score (all categories)", "total", rec["news_score"]))
    out.append(("tech", "SPY technicals (as used)", "total", rec.get("tech_mix_score", rec["tech_score"])))
    for s_ in SPANS:
        sc = chart_score(rec, s_)
        if sc is not None:
            out.append((f"chart:{s_}", f"{SPAN_NAMES[s_]} chart", "chart", sc))
    for c in rec.get("tech_components") or []:
        if c.get("key") in TECH_PARTS:
            out.append((f"part:{c['key']}", f"{TECH_PARTS[c['key']]} (120 Sessions)", "part", c["score"]))
    return out


def component_grades(rec: dict) -> dict:
    """Was each input right? An input that took a side (|score| >= 20) is right when SPY then moved
    that way after the scan; an input near zero made no call, so it isn't graded."""
    judged = judged_move(rec)
    if not judged:
        return {}
    _, ret = judged
    out = {}
    for key, _, _, score in input_scores(rec):
        side = abs(score) >= SIDE_MIN
        out[key] = {"score": score, "side": side, "hit": ((score > 0) == (ret > 0)) if side and ret else None}
    return out


def _corr(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 5:
        return None
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if sx == 0 or sy == 0:
        return None
    return round(sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy), 2)


def input_stats(preds: list[dict]) -> list[dict]:
    """For every input: how often it took a side, how often SPY then went its way, and how closely its
    score tracks the move after the scan (correlation, -1..1). This is what says which inputs
    actually predict price, as opposed to describing the day after the fact."""
    rows: dict[str, dict] = {}
    for p in preds:
        judged = judged_move(p)
        if not judged or is_surprise_day(p):  # one shock shouldn't make an input look misleading
            continue
        actual, ret = judged
        grades = component_grades(p)
        modes = {f"cat:{c['key']}": c.get("mode") for c in p.get("categories", [])}
        for key, name, group, score in input_scores(p):
            r = rows.setdefault(key, {"key": key, "name": name, "group": group, "xs": [], "ys": [],
                                      "sides": 0, "hits": 0, "bull": [], "bear": [], "quiet": 0,
                                      "rel_sides": 0, "rel_hits": 0})
            if modes.get(key) == "quiet":  # skipped that day (nothing scheduled, nothing new): no call made
                r["quiet"] += 1
                continue
            r["xs"].append(score)
            r["ys"].append(actual)
            g = grades.get(key) or {}
            if g.get("side"):
                r["sides"] += 1
                r["hits"] += 1 if g.get("hit") else 0
                (r["bull"] if score > 0 else r["bear"]).append(actual)
                if modes.get(key) == "release":  # how it does on its scheduled release days
                    r["rel_sides"] += 1
                    r["rel_hits"] += 1 if g.get("hit") else 0
    out = []
    for r in rows.values():
        hit_rate = round(r["hits"] / r["sides"] * 100, 1) if r["sides"] else None
        corr = _corr(r["xs"], r["ys"])
        if r["sides"] < MIN_SIDES:
            verdict = "too few days"
        elif hit_rate >= 55 and (corr is None or corr > 0):
            verdict = "predictive"
        elif hit_rate <= 45 and (corr is None or corr < 0):
            verdict = "misleading"
        else:
            verdict = "no clear edge"
        avg = lambda v: round(sum(v) / len(v), 1) if v else None  # noqa: E731
        out.append({"key": r["key"], "name": r["name"], "group": r["group"], "days": len(r["xs"]),
                    "sides": r["sides"], "hits": r["hits"], "hit_rate": hit_rate, "corr": corr,
                    "avg_when_bullish": avg(r["bull"]), "avg_when_bearish": avg(r["bear"]), "verdict": verdict,
                    "quiet_days": r["quiet"], "release_sides": r["rel_sides"], "release_hits": r["rel_hits"],
                    "release_hit_rate": round(r["rel_hits"] / r["rel_sides"] * 100, 1) if r["rel_sides"] else None})
    order = {"total": 0, "news": 1, "chart": 2, "part": 3}
    return sorted(out, key=lambda x: order.get(x["group"], 9))


@_one_at_a_time
def log_later_news(watch: dict | None, now: datetime | None = None) -> int:
    """Keep the headlines a quick update finds after today's prediction was made, marked as known
    before the open or out during the session. They're news the prediction couldn't have seen."""
    if not watch:
        return 0
    now = now or datetime.now(ET)
    preds = load_preds()
    rec = next((p for p in preds if p["target_date"] == now.date().isoformat() and not p.get("outcome")), None)
    if not rec:
        return 0
    scanned = datetime.fromisoformat(rec["scanned_at"]).astimezone(ET)
    opened = _session_time(rec["target_date"], SESSION_OPEN)
    closed = _close_at(date.fromisoformat(rec["target_date"]))  # 1:00 PM on a half day
    later = rec.setdefault("later_news", [])
    seen = {" ".join(x["title"].lower().split()) for x in later}
    added = 0
    for key, c in (watch.get("categories") or {}).items():
        for it in c.get("items") or []:
            try:
                t = datetime.fromisoformat(it["published"]).astimezone(ET)
            except (KeyError, TypeError, ValueError):
                continue
            k = " ".join((it.get("title") or "").lower().split())
            if t <= scanned or t >= closed or not k or k in seen:
                continue
            seen.add(k)
            later.append({"category": key, "title": it["title"], "source": it.get("source"), "url": it.get("url"),
                          "published": t.isoformat(), "phase": "before-open" if t < opened else "session"})
            added += 1
    if added:
        later.sort(key=lambda x: x["published"])
        rec["later_news"] = later[-60:]
        save_preds(preds)
    return added


def surprise_stats(graded: list[dict]) -> dict:
    """Surprise days (big news after the scan) apart from the rest, and how often SPY went the way
    the late news pointed: how well the late-news scores read the market's reaction."""
    days = [p for p in graded if is_surprise_day(p)]
    reacted = [p for p in graded if (p.get("surprise") or {}).get("status") == "scored"
               and abs(p["surprise"].get("score") or 0) >= SURPRISE_MIN and judged_move(p)]
    went = sum(1 for p in reacted if (p["surprise"]["score"] > 0) == (judged_move(p)[1] > 0))
    normal = [p for p in graded if not is_surprise_day(p)]
    hits = lambda rows: round(sum(1 for p in rows if p["outcome"]["direction_hit"]) / len(rows) * 100, 1) if rows else None  # noqa: E731
    return {"days": len(days), "hit_rate": hits(days), "normal_days": len(normal), "normal_hit_rate": hits(normal),
            "late_news_days": len(reacted), "reaction_hits": went,
            "reaction_rate": round(went / len(reacted) * 100, 1) if reacted else None,
            "dates": [p["target_date"] for p in days]}


def forecast_stats(preds: list[dict]) -> dict:
    """How good the close forecasts have been: direction, size of the miss, closes inside the range,
    and the AI's forecast against the score-based formula."""
    rows = [p["forecast"] for p in preds if (p.get("forecast") or {}).get("result")]
    if not rows:
        return {"count": 0}
    n = len(rows)
    r = [f["result"] for f in rows]
    avg = lambda xs: round(sum(xs) / len(xs), 2) if xs else None  # noqa: E731
    ai = [f for f in rows if f["result"].get("ai_miss_pct") is not None]
    last = rows[-20:]
    return {"count": n, "hit_rate": round(sum(x["direction_hit"] for x in r) / n * 100, 1),
            "last20_hit_rate": round(sum(f["result"]["direction_hit"] for f in last) / len(last) * 100, 1),
            "avg_miss_pct": avg([abs(x["miss_pct"]) for x in r]), "avg_miss_em": avg([x["miss_em"] for x in r]),
            "bias_pct": avg([x["miss_pct"] for x in r]),
            "in_range_rate": round(sum(x["in_range"] for x in r) / n * 100, 1),
            "ai_avg_miss_pct": avg([abs(f["result"]["ai_miss_pct"]) for f in ai]),
            "formula_avg_miss_pct": avg([abs(x["formula_miss_pct"]) for x in r]),
            "ai_hit_rate": round(sum(f["result"]["ai_direction_hit"] for f in ai) / len(ai) * 100, 1) if ai else None,
            "always_up_rate": round(sum(1 for x in r if x["actual_pct"] > 0) / n * 100, 1)}


def stats(preds: list[dict]) -> dict:
    graded = [p for p in preds if p.get("outcome")]

    def summarize(rows):
        if not rows:
            return {"count": 0, "hit_rate": None, "mean_abs_error": None, "direction_hits": 0}
        hits = sum(1 for p in rows if p["outcome"]["direction_hit"])
        return {"count": len(rows), "hit_rate": round(hits / len(rows) * 100, 1),
                "mean_abs_error": round(sum(abs(p["outcome"]["error"]) for p in rows) / len(rows), 1),
                "direction_hits": hits}

    out = {"all": summarize(graded), "last20": summarize(graded[-20:]),
           "pending": len(preds) - len(graded), "total": len(preds), "charts": chart_stats(preds),
           "inputs": input_stats(graded),
           "surprise": surprise_stats(graded),
           "forecast": forecast_stats(preds),
           "checkpoints": summarize([cp for p in graded for cp in p.get("checkpoints") or [] if cp.get("outcome")]),
           "timing": {"pre_open": summarize([p for p in graded if scan_timing(p)["kind"] == "pre-open"]),
                      "after_open": summarize([p for p in graded if scan_timing(p)["kind"] == "after-open"])}}
    if len(graded) >= 10:  # is the model improving? compare first and second half
        half = len(graded) // 2
        out["first_half"], out["second_half"] = summarize(graded[:half]), summarize(graded[half:])
    return out


def demo_spy():
    from .market_data import demo_series

    return demo_series(settings.ticker), None


def _demo_today(model: dict) -> dict:
    """Demo mode: today's scan, waiting for the close, so the live preview can be seen."""
    from .demo_data import sample_brief
    from .market_data import demo_series
    from .technicals import analyze

    from .market_data import frame_technicals

    vix = demo_series("^VIX")
    tech = analyze(demo_series(settings.ticker), vix).to_dict()
    tech["frames"] = {span: frame_technicals(settings.ticker, span, vix) for span in ("1d", "5d")}
    now = datetime.now(ET).replace(hour=8, minute=45, second=0, microsecond=0)
    rec = make_prediction(sample_brief(), tech, model, now)
    from . import forecast as fc_mod

    em = fc_mod.expected_move_pct(tech)
    ai = {"direction": "up", "change_pct": round(0.4 * em, 2), "close_low": None, "close_high": None, "prob_up": 58,
          "confidence": "medium", "drivers": ["Mega-cap earnings beat lifts futures (sample)", "1 Day chart above VWAP (sample)"],
          "risks": ["Oil spike on shipping disruptions (sample)"], "reasoning": "Sample forecast for demo mode."}
    rec["forecast"] = {**fc_mod.combine(ai, fc_mod.formula_pct(rec["overall"], em), fc_mod.prev_close(tech), em, model),
                       "made_at": now.isoformat(), "spy_at_forecast": tech["price"], "day_score": rec["overall"], "ai_ok": True}
    return rec


def history_payload() -> dict:
    if settings.demo_mode:
        from .demo_data import demo_learning_history

        preds, model = demo_learning_history()
        preds = preds + [_demo_today(model)]
        spy, quote = demo_spy()
    else:
        preds, model = load_preds(), load_model()
        spy, quote = None, None
        if any(not p["outcome"] for p in preds):
            from .market_data import get_daily, latest_quote

            spy, src = get_daily(settings.ticker)
            quote = latest_quote(settings.ticker)
            if src == "demo":
                spy = None  # never preview against sample data
    today = datetime.now(ET).date().isoformat()
    if spy is not None:
        preds = [{**p, "preview": preview(p, spy, quote, model)} if not p["outcome"] and p["target_date"] <= today else p
                 for p in preds]
    # Timing and per-input grades for every prediction (worked out here for ones saved before these existed).
    for p in preds:  # (sample days are built without it)
        if p.get("outcome") and "judged_score" not in p["outcome"]:
            rejudge(p["outcome"], p["overall"])
    preds = [{**p, "timing": p.get("timing") or scan_timing(p),
              "component_grades": p.get("component_grades") or component_grades(p)} for p in preds]
    return {"predictions": preds, "model": model, "stats": stats(preds),
            "categories": [{"key": c.key, "name": c.name} for c in CATEGORIES],
            "tech_parts": [{"key": k, "name": n} for k, n in TECH_PARTS.items()],
            "trade_style": trade_style(), "style_names": STYLE_NAMES,
            "grade_at": _next_grade_time().isoformat(),
            "demo": settings.demo_mode}
