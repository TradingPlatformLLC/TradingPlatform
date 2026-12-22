"""The day's final grade: explained and sent to the phone."""

import asyncio
from datetime import datetime

import pytest

from backend import day_review, learning, llm, main, notify, storage, user_settings

ET = day_review.ET
NOW = datetime(2026, 12, 21, 16, 30, tzinfo=ET)


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)


def graded(day="2026-12-21", hit=True, actual=0.62, **over):
    rec = {"target_date": day, "scanned_at": f"{day}T08:45:00-05:00", "overall": 28, "label": "Bullish",
           "news_score": 25, "tech_score": 30, "tech_mix_score": 31, "categories": [],
           "forecast": {"direction": "up", "change_pct": 0.35, "close": 682.40, "range": [678.9, 685.9],
                        "drivers": ["Earnings beat"], "risks": ["CPI"],
                        "result": {"close": 684.12, "actual_pct": actual, "actual_direction": "up" if actual > 0 else "down",
                                   "direction_hit": hit, "in_range": True, "miss_pct": round(0.35 - actual, 2)}},
           "outcome": {"close": 684.12, "return_pct": actual, "actual_score": 25, "judged_score": 24,
                       "direction_hit": hit, "horizon": "1-2dte", "after_scan": {"known_pct": 0.1, "return_pct": 0.5}},
           "component_grades": {"cat:earnings": {"score": 45, "side": True, "hit": hit},
                                "chart:1d": {"score": 34, "side": True, "hit": hit},
                                "cat:geopolitics": {"score": -40, "side": True, "hit": not hit},
                                "cat:sentiment": {"score": 5, "side": False, "hit": None}}}
    rec.update(over)
    return rec


def test_the_message_has_the_date_close_guess_and_verdict():
    title, msg, tags = day_review.compose(graded(), {"text": "Earnings carried the day.", "by": "ai"})
    assert title == "Final grade Mon Dec 21: RIGHT - SPY +0.62%" and tags == "white_check_mark"
    assert "Mon Dec 21 close: SPY 684.12 (+0.62%)" in msg
    assert "Guess (8:45 AM ET): ▲ up +0.35% -> 682.40, range 678.90-685.90" in msg
    assert "direction right · closed inside the range · missed by 0.27%" in msg
    assert "Day score: +28 Bullish vs actual +24 - right" in msg and msg.endswith("Why: Earnings carried the day.")


def test_rule_text_names_what_was_right_and_wrong():
    ok = day_review.rule_text(day_review.facts(graded()), True)
    assert "backed by Mega-Cap Earnings & Guidance (+45) and 1 Day chart (+34)" in ok and "rose 0.62%" in ok
    rec = graded(hit=False, actual=-0.80, surprise={"status": "scored", "score": -45, "headline": "Tariffs announced"})
    bad = day_review.rule_text(day_review.facts(rec), False)
    assert "leaned on Mega-Cap Earnings & Guidance (+45) and 1 Day chart (+34), but SPY fell 0.80%" in bad
    assert "Geopolitical" in bad and "News after the scan (scored -45) moved the market: Tariffs announced" in bad
    assert "Sentiment" not in bad                           # made no call


def test_only_recent_graded_days_are_sent_once():
    preds = [graded("2026-12-10"), graded("2026-12-18"), graded("2026-12-21"),
             {**graded("2026-12-22"), "forecast": {"direction": "up"}, "outcome": None}]
    assert [p["target_date"] for p in day_review.to_send(preds, NOW)] == ["2026-12-18", "2026-12-21"]
    day_review.mark_sent("2026-12-18")
    assert [p["target_date"] for p in day_review.to_send(preds, NOW)] == ["2026-12-21"]


def _setup(monkeypatch, preds, topic="spydesk-test-topic1"):
    learning.save_preds(preds)
    sent = []
    monkeypatch.setattr(notify, "send", lambda t, title, msg, tags="", priority=3: sent.append((title, msg)))

    async def no_ai(*a, **k):
        raise llm.LLMUnavailable("Ollama is off")
    monkeypatch.setattr(llm, "structured", no_ai)
    if topic:
        user_settings.update({"notify_topic": topic})
    return sent


def test_the_app_sends_it_and_saves_the_explanation(monkeypatch):
    sent = _setup(monkeypatch, [graded()])
    assert asyncio.run(main.send_final_grades(NOW)) == 1
    assert sent[0][0].startswith("Final grade Mon Dec 21: RIGHT") and "Why: The up call was backed by" in sent[0][1]
    rec = learning.load_preds()[0]
    assert rec["review"]["by"] == "rules" and rec["review"]["text"].startswith("The up call")
    assert asyncio.run(main.send_final_grades(NOW)) == 0 and len(sent) == 1     # once per day


def test_the_ai_writes_the_why_when_it_can(monkeypatch):
    sent = _setup(monkeypatch, [graded(hit=False, actual=-0.5)])

    async def ai(system, prompt, cls, retries=2):
        assert "Verdict: WRONG" in prompt and "Inputs that were wrong: Mega-Cap Earnings" in prompt
        return cls(why="Earnings optimism faded as yields jumped, and the down-pointing geopolitics news won out.")
    monkeypatch.setattr(llm, "structured", ai)
    asyncio.run(main.send_final_grades(NOW))
    assert sent[0][0].startswith("Final grade Mon Dec 21: WRONG") and "yields jumped" in sent[0][1]
    assert learning.load_preds()[0]["review"]["by"] == "ai"


def test_switched_off_or_no_topic_still_saves_the_review(monkeypatch):
    sent = _setup(monkeypatch, [graded()], topic=None)
    asyncio.run(main.send_final_grades(NOW))
    assert sent == [] and learning.load_preds()[0]["review"]["text"]


def test_a_failed_send_is_tried_again(monkeypatch):
    _setup(monkeypatch, [graded()])

    def down(*a, **k):
        raise OSError("no internet")
    monkeypatch.setattr(notify, "send", down)
    assert asyncio.run(main.send_final_grades(NOW)) == 0
    assert day_review.to_send(learning.load_preds(), NOW)            # not marked as sent
