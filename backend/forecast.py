"""The day's forecast: where SPY will close today.

Every full scan before the close makes one. The day's first is the original: saved in Score History, graded
and learned from. A later scan's is only shown below it (dashboard) and sent to the phone.

The day score (-100..+100) says how bullish or bearish the inputs read. The forecast turns everything
into an actual prediction of the end of the day:

  - the AI forecast: one model call that reads ALL of it – every news category with its reasoning,
    the 1 Day, 1 Week and 120 Sessions charts, the learned day score, SPY's move so far (overnight /
    pre-market), the volatility regime and the options market's expected move, today's events and
    any results already out, and its own track record – and predicts today's close: direction,
    % change from yesterday's close, the closing price, a likely closing range and the chance of
    closing up.
  - the formula forecast: the learned day score converted to a move with the same scale the grading
    uses (40 points = one VIX-expected daily move), so it is consistent with the learning.

The saved forecast blends the two with a learned weight (forecast_blend): after each graded day the
weight moves toward whichever was closer. Score History grades the forecast against the real close.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from . import scoring

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")

POINTS_PER_EM = 40          # same scale as the grading: 40 points = one expected daily move
BLEND_START = 0.6           # share of the AI forecast at first (the rest is the formula forecast)
BLEND_MIN, BLEND_MAX = 0.2, 0.9
BLEND_RATE = 0.05           # per graded day
FLAT_EM = 0.5               # a move under half an expected move counts as "flat" (as in the grading)
MAX_EM = 3.0                # a forecast beyond 3 expected moves is cut back


class DayForecast(BaseModel):
    direction: Literal["up", "down", "flat"] = Field(description="where SPY closes today versus yesterday's close")
    change_pct: float = Field(description="predicted % change from yesterday's close to today's close, e.g. 0.45 or -0.80")
    close_low: float = Field(description="low end of the likely closing price range")
    close_high: float = Field(description="high end of the likely closing price range")
    prob_up: int = Field(description="0-100: chance SPY closes above yesterday's close")
    confidence: Literal["low", "medium", "high"]
    drivers: list[str] = Field(description="up to 5 short reasons, most important first")
    risks: list[str] = Field(description="up to 3 things that would make this forecast wrong")
    reasoning: str = Field(description="2-4 sentences tying the inputs together")


SYSTEM = (
    "You are the forecaster for a SPY options desk. Before or early in the session you predict where SPY "
    "(the S&P 500 ETF) will CLOSE TODAY. Weigh every input you are given – news, all three charts, the "
    "move already made, volatility and the options market's priced move, scheduled events and your own "
    "track record. Be calibrated: most days SPY closes within about one expected move of yesterday's "
    "close, and 'flat' (under half an expected move) is a real answer. Don't simply copy the day score; "
    "a strong score in a quiet tape or a big event later in the day can change the call. Reply with JSON only."
)


# ---------------------------------------------------------------- numbers

def prev_close(tech: dict) -> float | None:
    """The close before today. (Working it back from today's % change is only a fallback: with no
    pre-market price yet, that % is still yesterday's move.)"""
    if tech.get("prev_close"):
        return round(float(tech["prev_close"]), 2)
    p, ch = tech.get("price"), tech.get("change_pct")
    if not p or ch is None:
        return None
    return round(p / (1 + ch / 100), 2)


def move_so_far(tech: dict) -> float:
    """SPY's % change from yesterday's close to the price at the scan (0 when there's no newer price)."""
    if tech.get("prev_close") and tech.get("price"):
        return round((tech["price"] / tech["prev_close"] - 1) * 100, 2)
    return float(tech.get("change_pct") or 0.0)


def expected_move_pct(tech: dict) -> float:
    vix = (tech.get("indicators") or {}).get("vix")
    return round(vix / math.sqrt(252), 3) if vix else 1.0


def formula_pct(overall: float, em: float, known_pct: float = 0.0, session_left: float = 1.0) -> float:
    """The learned day score as the day's % change from yesterday's close (40 points = one expected move).

    The learning trains the score on the move still to come after the scan (learning._after_scan), so
    the score is that remaining move, scaled to the part of the session still ahead (sqrt of it), on
    top of the move already made by the scan (`known_pct`: overnight / pre-market / so far today)."""
    rest = max(-MAX_EM, min(MAX_EM, overall / POINTS_PER_EM)) * em * math.sqrt(max(session_left, 0.0))
    return round(((1 + known_pct / 100) * (1 + rest / 100) - 1) * 100, 2)


def session_left(now: datetime) -> float:
    """The share of today's regular session still ahead (1.0 before the open, 0 after the close)."""
    from .market_calendar import market_close

    now = now.astimezone(ET)
    opened = now.replace(hour=9, minute=30, second=0, microsecond=0)
    h, m = market_close(now.date())
    closed = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if now <= opened:
        return 1.0
    return round(max(0.0, (closed - now) / (closed - opened)), 3)


def direction_of(pct: float, em: float) -> str:
    return "flat" if abs(pct) < FLAT_EM * em else ("up" if pct > 0 else "down")


def blend_of(model: dict) -> float:
    return float((model.get("forecast_blend") or {}).get("ai", BLEND_START))


def combine(ai: dict | None, formula: float, prev: float, em: float, model: dict, left: float = 1.0) -> dict:
    """The saved forecast: the AI's and the formula's % change blended with the learned weight."""
    w = blend_of(model) if ai else 0.0
    ai_pct = ai["change_pct"] if ai else None
    pct = round(w * ai_pct + (1 - w) * formula, 2) if ai else formula
    pct = max(-MAX_EM * em, min(MAX_EM * em, pct))
    close = round(prev * (1 + pct / 100), 2)
    lo, hi = (ai["close_low"], ai["close_high"]) if ai else (None, None)
    if not lo or not hi or not (lo <= close <= hi) or hi - lo > prev * 4 * em / 100:
        # about the middle 55% of normal days, narrower as less of the session is left
        half = prev * 0.6 * em / 100 * math.sqrt(max(left, 0.05))
        lo, hi = close - half, close + half
    return {"change_pct": pct, "close": close, "range": [round(lo, 2), round(hi, 2)],
            "direction": direction_of(pct, em), "prob_up": ai["prob_up"] if ai else None,
            "confidence": ai["confidence"] if ai else "low", "drivers": ai["drivers"][:5] if ai else [],
            "risks": ai["risks"][:3] if ai else [], "reasoning": ai["reasoning"] if ai else "",
            "ai_pct": ai_pct, "ai_direction": ai["direction"] if ai else None, "formula_pct": formula,
            "blend_ai": round(w, 3), "prev_close": prev, "em_pct": em}


# ---------------------------------------------------------------- the AI forecast

def _track_record(history: list[dict]) -> str:
    graded = [p["forecast"] for p in history if (p.get("forecast") or {}).get("result")][-20:]
    if not graded:
        return "No graded forecasts yet."
    n = len(graded)
    hits = sum(1 for f in graded if f["result"]["direction_hit"])
    bias = sum(f["change_pct"] - f["result"]["actual_pct"] for f in graded) / n
    miss = sum(abs(f["change_pct"] - f["result"]["actual_pct"]) for f in graded) / n
    ai = [f for f in graded if f.get("ai_pct") is not None]
    ai_bias = sum(f["ai_pct"] - f["result"]["actual_pct"] for f in ai) / len(ai) if ai else None
    return (f"Last {n} forecasts: direction right {hits}/{n}, average miss {miss:.2f}%, average bias "
            f"{bias:+.2f}% ({'too bullish' if bias > 0.05 else 'too bearish' if bias < -0.05 else 'balanced'})"
            + (f"; your own (AI) forecasts were biased {ai_bias:+.2f}%" if ai_bias is not None else "") + ".")


def build_prompt(brief: dict, tech: dict, technical_summary: str, events: list[dict], overall: float,
                 news: float, model: dict, history: list[dict], now: datetime) -> str:
    from .event_results import result_text

    prev = prev_close(tech)
    em = expected_move_pct(tech)
    moved = move_so_far(tech)
    cats = "\n".join(
        f"- {c['name']}: quiet today (nothing scheduled, nothing new; not counted)" if c.get("quiet") else
        f"- {c['name']}: {c['score']:+.0f} (confidence {c['confidence']:.1f})"
        + (f" [scheduled release day: {', '.join(c['release_events'])}]" if c.get("mode") == "release" else "")
        + f". {c.get('headline', '')}. {c.get('rationale', '')}" for c in brief["categories"])
    ev = "\n".join(f"- {e.get('time_et') or 'TBD'}: {e['title']} [{e.get('importance', '')}]"
                   + (f" – RESULT: {result_text(e['result'])}" if e.get("result")
                      else f" – forecast {e['forecast']}" if e.get("forecast") else "") for e in events) or "- none"
    stats = []
    from .learning import input_stats

    for r in input_stats([p for p in history if p.get("outcome")]):
        if r["verdict"] in ("predictive", "misleading"):
            stats.append(f"{r['name']} has been {r['verdict']} ({r['hit_rate']}% of {r['sides']} calls right)")
    return (
        f"Now: {now:%A %B %d, %Y %I:%M %p} ET. Predict where SPY closes TODAY.\n"
        f"Yesterday's close: {prev}. SPY now: {tech['price']} ({moved:+.2f}% vs yesterday's close"
        f"{' – pre-market price' if tech.get('provisional') else ''}).\n"
        + (f"The session is under way: {session_left(now) * 100:.0f}% of it is left, so what matters is the move still "
           f"to come from SPY's price now, and the closing range should be narrower than before the open.\n"
           if session_left(now) < 1 else "") +
        f"Normal daily move (VIX-implied, 1 expected move): ±{em:.2f}% = ±${prev * em / 100 if prev else 0:.2f}.\n\n"
        f"## Learned day score: {overall:+.0f} ({scoring.label_for(overall)}); news {news:+.0f}. The score is about "
        f"the move still to come from here; with the {moved:+.2f}% already made, it alone points to "
        f"about {formula_pct(overall, em, moved, session_left(now)):+.2f}% from yesterday's close.\n\n"
        f"## News categories (from the scan that just ran)\n{cats}\n\n"
        f"## Daily briefing\n{brief.get('summary', '')[:2500]}\n\n"
        f"## Charts, volatility and the options market\n{technical_summary}\n\n"
        f"## Today's events\n{ev}\n\n"
        f"## Track record\n{_track_record(history)}\n"
        + (("Inputs with a proven record: " + "; ".join(stats) + ".\n") if stats else "")
        + "\nGive the closing forecast: direction, % change from yesterday's close, the likely closing range "
          "(prices), the chance of closing up, confidence, the main drivers and the risks."
    )


async def ai_forecast(prompt: str, prev: float, em: float) -> dict | None:
    from . import llm

    try:
        f = await llm.structured(SYSTEM, prompt, DayForecast)
    except Exception as exc:
        log.warning("the AI forecast failed: %s", exc)
        return None
    pct = max(-MAX_EM * em, min(MAX_EM * em, float(f.change_pct)))
    lo, hi = sorted((float(f.close_low), float(f.close_high)))
    if prev and not (prev * 0.85 < lo < prev * 1.15 and prev * 0.85 < hi < prev * 1.15):
        lo = hi = None  # not prices near SPY's: ignore the range
    return {"direction": f.direction, "change_pct": round(pct, 2), "close_low": lo, "close_high": hi,
            "prob_up": max(0, min(100, int(f.prob_up))), "confidence": f.confidence,
            "drivers": [d for d in f.drivers if d][:5], "risks": [r for r in f.risks if r][:3],
            "reasoning": f.reasoning.strip()}


async def make(brief: dict, tech: dict, technical_summary: str, events: list[dict], model: dict,
               history: list[dict], now: datetime | None = None) -> dict | None:
    """A full scan's forecast of today's close (None if SPY's price isn't known)."""
    from .learning import chart_scores, mixed_tech

    now = now or datetime.now(ET)
    prev = prev_close(tech)
    if not prev:
        return None
    em = expected_move_pct(tech)
    frames = {s: f["score"] for s, f in (tech.get("frames") or {}).items() if f}
    scores = chart_scores(tech.get("components"), tech["score"], model, frames)
    news = scoring.news_composite(brief["categories"], model["multipliers"])
    tech_mix = mixed_tech(scores, model)
    b = model["blend"]
    overall = scoring.overall_score(news, tech_mix, b["news"], b["technicals"])
    ai = await ai_forecast(build_prompt(brief, tech, technical_summary, events, overall, news, model, history, now),
                           prev, em)
    out = combine(ai, formula_pct(overall, em, move_so_far(tech), session_left(now)), prev, em, model,
                  session_left(now))
    out.update(made_at=now.isoformat(), spy_at_forecast=tech["price"], day_score=overall, ai_ok=ai is not None)
    return out


# ---------------------------------------------------------------- grading and learning

def grade(fc: dict, close: float, prev: float | None = None) -> dict:
    """The forecast against the real close (and the official previous close, when known)."""
    prev, em = prev or fc["prev_close"], fc.get("em_pct") or 1.0
    actual = round((close / prev - 1) * 100, 2)
    act_dir = direction_of(actual, em)
    # Same rule as the day score's grading: a flat call is right if SPY stayed flat; an up or down call
    # is right if SPY closed that way.
    hit = act_dir == "flat" if fc["direction"] == "flat" else (actual > 0) == (fc["change_pct"] > 0)
    lo, hi = fc["range"]
    out = {"close": round(close, 2), "actual_pct": actual, "actual_direction": act_dir, "direction_hit": bool(hit),
           "miss_pct": round(fc["change_pct"] - actual, 2), "miss_em": round(abs(fc["change_pct"] - actual) / em, 2),
           "in_range": lo <= close <= hi}
    if fc.get("ai_pct") is not None:
        out["ai_miss_pct"] = round(fc["ai_pct"] - actual, 2)
        out["ai_direction_hit"] = (fc["ai_pct"] > 0) == (actual > 0)
    out["formula_miss_pct"] = round(fc["formula_pct"] - actual, 2)
    return out


def learn(fc: dict, model: dict) -> dict | None:
    """Move the AI/formula blend toward whichever forecast was closer. Returns the change, if any."""
    r = fc.get("result")
    if not r or fc.get("ai_pct") is None:
        return None
    em = fc.get("em_pct") or 1.0
    gap = (abs(r["formula_miss_pct"]) - abs(r["ai_miss_pct"])) / em  # > 0: the AI was closer
    old = blend_of(model)
    new = round(max(BLEND_MIN, min(BLEND_MAX, old + BLEND_RATE * max(-1.0, min(1.0, gap)))), 4)
    model["forecast_blend"] = {"ai": new}
    if abs(new - old) < 0.001:
        return None
    return {"key": "forecast_blend", "side": "ai", "old": round(old, 3), "new": round(new, 3),
            "text": f"Forecast blend: AI {old * 100:.0f}% → {new * 100:.0f}% (the "
                    f"{'AI' if new > old else 'score-based formula'} forecast was closer: AI {fc['ai_pct']:+.2f}%, "
                    f"formula {fc['formula_pct']:+.2f}%, actual {r['actual_pct']:+.2f}%)."}
