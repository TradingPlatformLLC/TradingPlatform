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

import math
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from . import scoring, storage
from .categories import CATEGORIES, CATEGORY_BY_KEY
from .config import settings
from .market_calendar import is_trading_day
from .technicals import label_for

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


# ---------------------------------------------------------------- model

def default_model() -> dict:
    total = settings.weight_news + settings.weight_technicals
    return {
        "multipliers": {c.key: {"pos": 1.0, "neg": 1.0} for c in CATEGORIES},
        "blend": {"news": settings.weight_news / total, "technicals": settings.weight_technicals / total},
        "updates": 0,
        "created_at": datetime.now(ET).isoformat(),
        "log": [],
    }


def load_model() -> dict:
    model = storage.load(MODEL_KEY) or default_model()
    for c in CATEGORIES:  # categories added later start neutral
        model["multipliers"].setdefault(c.key, {"pos": 1.0, "neg": 1.0})
    return model


def predict(categories: list[dict], tech_score: float, model: dict) -> tuple[float, float]:
    """Return (news_score, overall_score) using the model's learned weights."""
    news = scoring.news_composite(categories, model["multipliers"])
    b = model["blend"]
    return news, scoring.overall_score(news, tech_score, b["news"], b["technicals"])


# ---------------------------------------------------------------- recording

def target_day(now: datetime) -> date:
    """The trading day a scan at `now` is predicting: today if before the close, else the next one."""
    d = now.date()
    if is_trading_day(d) and (now.hour, now.minute) < (16, 0):
        return d
    d += timedelta(days=1)
    while not is_trading_day(d):
        d += timedelta(days=1)
    return d


def record_prediction(brief: dict, tech: dict, model: dict, now: datetime | None = None) -> dict:
    now = now or datetime.now(ET)
    news, overall = predict(brief["categories"], tech["score"], model)
    vix = tech.get("indicators", {}).get("vix")
    rec = {
        "target_date": target_day(now).isoformat(),
        "scanned_at": now.isoformat(),
        "categories": [{"key": c["key"], "score": c["score"], "confidence": c["confidence"],
                        "headline": c.get("headline", "")} for c in brief["categories"]],
        "news_score": news,
        "tech_score": tech["score"],
        "overall": overall,
        "label": label_for(overall),
        "spy_at_scan": tech.get("price"),
        "expected_move_pct": round(vix / math.sqrt(252), 3) if vix else None,
        "outcome": None,
        "learned": False,
    }
    preds = [p for p in storage.load(PRED_KEY, []) if not (p["target_date"] == rec["target_date"] and not p["outcome"])]
    if any(p["target_date"] == rec["target_date"] for p in preds):
        return rec  # that day is already graded; keep the original prediction
    preds.append(rec)
    preds.sort(key=lambda p: p["target_date"])
    storage.save(PRED_KEY, preds[-500:])
    return rec


# ---------------------------------------------------------------- grading

def actual_score(return_pct: float, expected_move_pct: float | None) -> float:
    em = expected_move_pct or 1.0  # fall back to "1% = one expected move"
    return round(max(-100.0, min(100.0, return_pct / em * POINTS_PER_EXPECTED_MOVE)), 1)


def grade(rec: dict, spy: pd.DataFrame) -> dict | None:
    """Fill in the outcome if the target day's close is available."""
    closes = spy["Close"]
    idx = [d.date().isoformat() for d in closes.index]
    if rec["target_date"] not in idx:
        return None
    i = idx.index(rec["target_date"])
    if i == 0:
        return None
    close, prev = float(closes.iloc[i]), float(closes.iloc[i - 1])
    ret = (close / prev - 1) * 100
    act = actual_score(ret, rec.get("expected_move_pct"))
    pred = rec["overall"]
    if abs(pred) < 20:
        hit = abs(act) < 20
    else:
        hit = (pred > 0) == (ret > 0)
    return {"close": round(close, 2), "prev_close": round(prev, 2), "return_pct": round(ret, 2),
            "actual_score": act, "actual_label": label_for(act), "error": round(act - pred, 1),
            "direction_hit": hit}


def _day_complete(target: str, now: datetime) -> bool:
    d = date.fromisoformat(target)
    return d < now.date() or (d == now.date() and (now.hour, now.minute) >= (16, 15))


# ---------------------------------------------------------------- learning

def learn(rec: dict, model: dict) -> list[dict]:
    """One learning step from a graded prediction. Mutates `model`; returns the changes made."""
    out = rec["outcome"]
    news, pred = predict(rec["categories"], rec["tech_score"], model)  # what today's model would say
    err = out["actual_score"] - pred
    e = err / 100.0
    breakdown = scoring.news_breakdown(rec["categories"], model["multipliers"])
    damp = 0.75 if scoring.is_divergent(news, rec["tech_score"]) else 1.0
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
    norm = NLMS_EPS + sum(g * g for g in grads.values())
    for c in rec["categories"]:
        if c["score"] == 0:
            continue
        side = "pos" if c["score"] > 0 else "neg"
        m = model["multipliers"][c["key"]]
        old = m[side]
        step = LEARNING_RATE * e * grads[(c["key"], side)] / norm
        step = max(-MAX_STEP, min(MAX_STEP, step))
        new = old + step
        new -= SHRINK * (new - 1.0)  # gentle pull back toward 1 so old lessons fade without new evidence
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
                        f"(predicted {pred:+.0f}, actual {out['actual_score']:+.0f}), so similar news will "
                        f"count {'more' if stronger else 'less'} next time.",
            })

    # news vs technicals: move weight toward whichever pointed the right way
    raw_n = blend["news"] + BLEND_LEARNING_RATE * e * (news / 100.0)
    raw_t = blend["technicals"] + BLEND_LEARNING_RATE * e * (rec["tech_score"] / 100.0)
    raw_n, raw_t = max(0.05, raw_n), max(0.05, raw_t)
    new_news = max(BLEND_MIN, min(BLEND_MAX, raw_n / (raw_n + raw_t)))
    if abs(new_news - blend["news"]) >= 0.001:
        changes.append({"key": "blend", "side": "news", "old": round(blend["news"], 3), "new": round(new_news, 3),
                        "text": f"News vs technicals blend: news {blend['news'] * 100:.0f}% → {new_news * 100:.0f}% "
                                f"({'news' if new_news > blend['news'] else 'the chart'} was the better guide this time)."})
        blend["news"], blend["technicals"] = round(new_news, 4), round(1 - new_news, 4)

    model["updates"] = model.get("updates", 0) + 1
    model["log"] = (model.get("log", []) + [{
        "target_date": rec["target_date"], "predicted": pred, "actual": out["actual_score"],
        "return_pct": out["return_pct"], "changes": changes,
    }])[-200:]
    return changes


def update(spy: pd.DataFrame, data_is_real: bool, now: datetime | None = None) -> int:
    """Grade every finished prediction and learn from each new one, oldest first. Returns how many."""
    if not data_is_real:
        return 0  # never grade against sample data
    now = now or datetime.now(ET)
    preds = storage.load(PRED_KEY, [])
    pending = [p for p in preds if not p["outcome"] and _day_complete(p["target_date"], now)]
    if not pending:
        return 0
    model = load_model()
    n = 0
    for rec in sorted(pending, key=lambda p: p["target_date"]):
        outcome = grade(rec, spy)
        if outcome is None:
            continue
        rec["outcome"] = outcome
        rec["adjustments"] = learn(rec, model)
        rec["learned"] = True
        n += 1
    if n:
        storage.save(PRED_KEY, preds)
        storage.save(MODEL_KEY, model)
    return n


def reset() -> dict:
    model = default_model()
    storage.save(MODEL_KEY, model)
    return model


# ---------------------------------------------------------------- reporting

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
           "pending": len(preds) - len(graded), "total": len(preds)}
    if len(graded) >= 10:  # is the model improving? compare first and second half
        half = len(graded) // 2
        out["first_half"], out["second_half"] = summarize(graded[:half]), summarize(graded[half:])
    return out


def history_payload() -> dict:
    if settings.demo_mode:
        from .demo_data import demo_learning_history

        preds, model = demo_learning_history()
    else:
        preds, model = storage.load(PRED_KEY, []), load_model()
    return {"predictions": preds, "model": model, "stats": stats(preds),
            "categories": [{"key": c.key, "name": c.name} for c in CATEGORIES],
            "demo": settings.demo_mode}
