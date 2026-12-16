from backend.scoring import alignment, news_composite, overall_score, trade_bias


def cats(scores, conf=0.8):
    keys = ["geopolitics", "fed_rates", "inflation", "economy", "earnings", "corporate", "policy", "sentiment"]
    return [{"key": k, "score": s, "confidence": conf} for k, s in zip(keys, scores)]


def test_quiet_day_is_neutral():
    assert abs(news_composite(cats([0, 5, -5, 0, 3, 0, 0, 2]))) < 10


def test_single_shock_dominates():
    # A new war (-90) with everything else quiet should be clearly bearish, not averaged away.
    assert news_composite(cats([-90, 0, 0, 0, 0, 0, 0, 0])) < -35


def test_low_confidence_counts_less():
    hi = news_composite([{"key": "earnings", "score": 60, "confidence": 0.9},
                         {"key": "inflation", "score": -60, "confidence": 0.1}])
    assert hi > 0


def test_overall_and_divergence_damping():
    assert overall_score(60, 60, 0.55, 0.45) == 60
    damped = overall_score(60, -40, 0.55, 0.45)
    assert damped < (60 * 0.55 - 40 * 0.45)  # pulled toward zero... and stays below raw
    assert alignment(60, -40)["status"] == "divergent"
    assert alignment(50, 30)["status"] == "confirmed"
    assert alignment(5, -5)["status"] == "neutral"
    # a side within ±15 of zero is flat: it can't confirm or contradict the other
    assert alignment(20, -1.5)["status"] == "unconfirmed" and "DIVERGENCE" not in alignment(20, -1.5)["text"]
    assert alignment(50, 2)["status"] == "unconfirmed"
    assert alignment(3, -40)["status"] == "unconfirmed" and "CHART-LED" in alignment(3, -40)["text"]
    assert alignment(15, -15)["status"] == "divergent"


def test_bias():
    b = trade_bias(70, alignment(70, 60), None, high_impact_today=True)
    assert b["bias"] == "Strongly bullish" and b["cautions"]
    assert trade_bias(0, alignment(0, 0), None, False)["bias"] == "Neutral"
