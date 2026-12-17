"""Combine category scores and SPY technicals into the overall day score (-100..100)."""

from __future__ import annotations

from .categories import CATEGORY_BY_KEY
from .technicals import label_for


def _clamp(x: float, lo: float = -100.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


def news_breakdown(category_scores: list[dict], multipliers: dict | None = None) -> dict:
    """Blend category scores into one news score, and report how much each category counted.

    A plain average would let six quiet categories drown out a war breaking out, so the
    composite mixes a confidence-weighted average (70%) with the single most extreme
    high-impact category (30%). Each category dict needs: key, score, confidence (0..1).

    `multipliers` holds the learned calibration, {key: {"pos": x, "neg": y}}: a category's
    score is scaled by its bullish (pos) or bearish (neg) multiplier before blending, so a
    category whose news has historically moved SPY harder than scored counts for more.
    Returns {"score", "adjusted": {key: score}, "shares": {key: share of the composite}}.

    Quiet categories (nothing scheduled and nothing new today, see catalyst_schedule.py) are left
    out, so a quiet inflation day doesn't water down a war breaking out.
    """
    category_scores = [c for c in category_scores if not c.get("quiet")]
    if not category_scores:
        return {"score": 0.0, "adjusted": {}, "shares": {}}
    multipliers = multipliers or {}
    adjusted, weights = {}, {}
    for c in category_scores:
        m = multipliers.get(c["key"], {})
        mult = m.get("pos", 1.0) if c["score"] > 0 else m.get("neg", 1.0)
        adjusted[c["key"]] = _clamp(c["score"] * mult)
        base = CATEGORY_BY_KEY[c["key"]].weight if c["key"] in CATEGORY_BY_KEY else 1.0
        weights[c["key"]] = base * max(0.05, float(c.get("confidence", 0.5)))
    total_w = sum(weights.values())
    avg = sum(adjusted[k] * w for k, w in weights.items()) / total_w
    extreme_key = max(weights, key=lambda k: abs(adjusted[k]) * weights[k])
    shares = {k: 0.7 * w / total_w + (0.3 if k == extreme_key else 0.0) for k, w in weights.items()}
    score = round(_clamp(0.7 * avg + 0.3 * adjusted[extreme_key]), 1)
    return {"score": score, "adjusted": {k: round(v, 1) for k, v in adjusted.items()}, "shares": shares}


def news_composite(category_scores: list[dict], multipliers: dict | None = None) -> float:
    return news_breakdown(category_scores, multipliers)["score"]


ALIGN_MIN = 15  # a side counts as pointing somewhere only from ±15; closer to 0 it's "flat"


def alignment(news: float, tech: float) -> dict:
    """Does SPY's price action confirm what the news says?

    Only a side at least ALIGN_MIN from zero counts as pointing a direction, the same threshold the
    overall score uses before it marks a day divergent, so a chart at -1 never "disagrees" with news."""
    def side(x: float) -> str:
        return "positive" if x > 0 else "negative"

    news_on, tech_on = abs(news) >= ALIGN_MIN, abs(tech) >= ALIGN_MIN
    if not news_on and not tech_on:
        return {"status": "neutral", "text": "News and price action are both muted – expect chop / range trading."}
    if news_on and tech_on and (news > 0) == (tech > 0):
        return {"status": "confirmed",
                "text": "SPY technicals CONFIRM the news read – higher conviction in the "
                        f"{'bullish' if news + tech > 0 else 'bearish'} bias."}
    if news_on and tech_on:
        return {"status": "divergent",
                "text": f"DIVERGENCE: news is {side(news)} but SPY's chart is {side(tech)}. Lower "
                        "conviction – size down or wait for confirmation."}
    if news_on:
        return {"status": "unconfirmed",
                "text": f"NOT CONFIRMED YET: news is {side(news)} ({news:+.0f}) but SPY's chart is flat ({tech:+.0f}). "
                        f"Wait for price to start moving {'up' if news > 0 else 'down'} before leaning on the news."}
    return {"status": "unconfirmed",
            "text": f"CHART-LED: SPY's chart is {side(tech)} ({tech:+.0f}) while the news is quiet ({news:+.0f}). "
                    "The move has no clear news driver – it can fade without one."}


def is_divergent(news: float, tech: float) -> bool:
    return (news >= 0) != (tech >= 0) and abs(news) >= 15 and abs(tech) >= 15


def overall_score(news: float, tech: float, w_news: float, w_tech: float) -> float:
    total = w_news + w_tech
    raw = (news * w_news + tech * w_tech) / total if total else 0.0
    # A divergent day gets pulled toward zero: the market is not confirming the story.
    if is_divergent(news, tech):
        raw *= 0.75
    return round(_clamp(raw), 1)


def trade_bias(score: float, align: dict, expected_move: dict | None, high_impact_today: bool,
               vol: dict | None = None) -> dict:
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
    if vol and vol.get("term") == "backwardation":
        cautions.append("Volatility: the VIX curve is inverted (stress) – expect bigger moves; avoid undefined-risk short premium.")
    elif vol and vol.get("premium") == "rich":
        cautions.append("Volatility: options are rich versus SPY's recent moves – credit spreads get paid well; "
                        "buying options costs more than usual.")
    elif vol and vol.get("premium") == "cheap":
        cautions.append("Volatility: options are cheap versus SPY's recent moves – favor debit spreads or long options "
                        "over selling premium.")
    return {
        "label": label,
        "bias": bias,
        "idea": idea,
        "confidence": confidence,
        "cautions": cautions,
        "expected_move": expected_move,
        "disclaimer": "Decision support only, not financial advice. Options can lose 100% of premium.",
    }


def tech_breakdown(components: list[dict], multipliers: dict | None = None) -> dict:
    """The technical score with learned per-part multipliers (pos for a bullish reading, neg for a
    bearish one). Without multipliers this is the plain weighted average the SPY page shows."""
    total_w = sum(c["weight"] for c in components) or 1.0
    adjusted, weights = {}, {}
    for c in components:
        key = c.get("key") or c["name"]
        m = (multipliers or {}).get(key, {})
        mult = m.get("pos" if c["score"] > 0 else "neg", 1.0) if c["score"] else 1.0
        adjusted[key] = c["score"] * mult
        weights[key] = c["weight"] / total_w
    score = sum(adjusted[k] * weights[k] for k in adjusted)
    return {"score": round(max(-100.0, min(100.0, score)), 1), "adjusted": adjusted, "weights": weights}
