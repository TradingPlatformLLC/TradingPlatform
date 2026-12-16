"""Combine category scores and SPY technicals into the overall day score (-100..100)."""

from __future__ import annotations

from .categories import CATEGORY_BY_KEY
from .technicals import label_for


def _clamp(x: float, lo: float = -100.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


def news_composite(category_scores: list[dict]) -> float:
    """Blend category scores into one news score.

    A plain average would let six quiet categories drown out a war breaking out, so the
    composite mixes a confidence-weighted average (70%) with the single most extreme
    high-impact category (30%). Each category dict needs: key, score, confidence (0..1).
    """
    if not category_scores:
        return 0.0
    weighted, total_w = 0.0, 0.0
    extreme, extreme_strength = 0.0, 0.0
    for c in category_scores:
        base = CATEGORY_BY_KEY[c["key"]].weight if c["key"] in CATEGORY_BY_KEY else 1.0
        w = base * max(0.05, float(c.get("confidence", 0.5)))
        weighted += c["score"] * w
        total_w += w
        strength = abs(c["score"]) * w
        if strength > extreme_strength:
            extreme, extreme_strength = c["score"], strength
    avg = weighted / total_w if total_w else 0.0
    return round(_clamp(0.7 * avg + 0.3 * extreme), 1)


def alignment(news: float, tech: float) -> dict:
    """Does SPY's price action confirm what the news says?"""
    if abs(news) < 15 and abs(tech) < 15:
        return {"status": "neutral", "text": "News and price action are both muted – expect chop / range trading."}
    if (news >= 0) == (tech >= 0):
        return {"status": "confirmed",
                "text": "SPY technicals CONFIRM the news read – higher conviction in the "
                        f"{'bullish' if news + tech > 0 else 'bearish'} bias."}
    return {"status": "divergent",
            "text": f"DIVERGENCE: news is {'positive' if news > 0 else 'negative'} but SPY's chart is "
                    f"{'positive' if tech > 0 else 'negative'}. Lower conviction – size down or wait for confirmation."}


def overall_score(news: float, tech: float, w_news: float, w_tech: float) -> float:
    total = w_news + w_tech
    raw = (news * w_news + tech * w_tech) / total if total else 0.0
    # A divergent day gets pulled toward zero: the market is not confirming the story.
    if (news >= 0) != (tech >= 0) and abs(news) >= 15 and abs(tech) >= 15:
        raw *= 0.75
    return round(_clamp(raw), 1)


def trade_bias(score: float, align: dict, expected_move: dict | None, high_impact_today: bool) -> dict:
    """Translate the day score into a plain-language SPY options posture (decision support only)."""
    label = label_for(score)
    if score >= 60:
        bias, idea = "Strongly bullish", "Favor calls / call debit spreads or bull put spreads; buy dips toward support."
    elif score >= 20:
        bias, idea = "Bullish", "Lean long: bull put spreads or modest call positions; avoid fighting the trend."
    elif score > -20:
        bias, idea = "Neutral", ("Range-bound expectations: iron condors / credit spreads outside the expected "
                                 "move, or stay flat until a direction emerges.")
    elif score > -60:
        bias, idea = "Bearish", "Lean short: bear call spreads or modest put positions; sell rallies into resistance."
    else:
        bias, idea = "Strongly bearish", "Favor puts / put debit spreads or bear call spreads; respect downside momentum."

    confidence = min(100, round(abs(score) * (1.0 if align["status"] == "confirmed" else 0.6)))
    cautions = []
    if align["status"] == "divergent":
        cautions.append("News and chart disagree – reduce size or wait for confirmation.")
    if high_impact_today:
        cautions.append("High-impact event today – expect volatility around the release; "
                        "consider waiting until after it or using defined-risk spreads.")
    return {
        "label": label,
        "bias": bias,
        "idea": idea,
        "confidence": confidence,
        "cautions": cautions,
        "expected_move": expected_move,
        "disclaimer": "Decision support only, not financial advice. Options can lose 100% of premium.",
    }
