"""Phone notifications through ntfy: the message, when it's sent, and the Settings."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from backend import learning, main, notify, storage, user_settings

REAL_PREDICTION_BLOCKED = learning.prediction_blocked


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    main.notify_state.update(last_sent=None, last_title=None, error=None)
    monkeypatch.setattr(main.learning, "prediction_blocked", lambda now: None)   # as if in the session


DASH = {
    "overall": {"score": 34.2, "label": "Bullish", "news_score": 40.1, "technical_score": 25.4,
                "alignment": {"status": "confirmed"}},
    "bias": {"bias": "Bullish", "idea": "Lean long: bull put spreads.",
             "cautions": ["High-impact event today – expect volatility around the release."]},
    "saved_prediction": {"forecast": {"direction": "up", "change_pct": 0.42, "close": 683.12,
                                      "range": [680.5, 686.0], "prob_up": 62}},
    "events_today": [{"date": "2026-12-18", "time_et": "8:30 AM ET", "title": "CPI m/m", "importance": "high",
                      "forecast": "0.3%"},
                     {"date": "2026-12-18", "time_et": "9:00 AM ET", "title": "FOMC Member Bowman Speaks",
                      "importance": "low"}],
    "technicals": {"price": 680.25, "change_pct": 0.3,
                   "quote": {"price": 680.25, "change_pct": 0.3, "ref_close": 678.2, "session": "pre-market"},
                   "vol_regime": {"vix": 16.0},
                   "straddle": {"expiry": "2026-12-18", "move": 5.1, "move_pct": 0.75, "range": [675.15, 685.35]}},
}


def test_message_has_the_scores_in_the_users_time_zone():
    from datetime import datetime
    now = datetime(2026, 12, 18, 8, 52, tzinfo=notify.ET)
    title, msg, tags = notify.compose(DASH, "America/Chicago", now=now)
    lines = msg.splitlines()
    assert title == "Fri Dec 18 - SPY +34 Bullish (Morning scan)"
    assert lines[0] == "Friday, December 18, 2026 · 7:52 AM CST"
    assert lines[1] == "SPY 680.25 (+0.30% from the 678.20 close) · pre-market"
    assert lines[2] == "Expected range by today's (Fri Dec 18) close: 675.15–685.35 (±$5.10, ±0.75%)"
    assert lines[3] == "Day score +34 Bullish · News +40 · Charts +25 · confirmed"
    assert "Today's close forecast: ▲ +0.42% → 683.12 (680.50–686.00) · 62% chance up" in msg
    assert "Options: Bullish – Lean long" in msg and "⚠ High-impact event" in msg
    assert "Today: 7:30 AM CST CPI m/m (forecast 0.3%)" in msg and "Bowman" not in msg   # low impact left out
    assert "Market closed" not in msg
    assert tags == "chart_with_upwards_trend"


def test_the_range_is_always_to_todays_close():
    """1-2 DTE's straddle is for the next trading day: the message shows the VIX range for today instead."""
    from datetime import datetime
    now = datetime(2026, 12, 18, 9, 0, tzinfo=notify.ET)
    monday = {"expiry": "2026-12-21", "move": 7.0, "move_pct": 1.03, "range": [673.0, 687.0]}
    line = notify.range_line(monday, now, 680.0, 16.0)
    assert line.startswith("Expected range by today's (Fri Dec 18) close: ") and "VIX estimate" in line
    assert "Dec 21" not in line
    assert notify.range_line(monday, now) is None                       # no VIX: no line rather than Monday's


def test_after_the_close_no_range_and_it_says_the_market_is_closed(monkeypatch):
    from datetime import datetime
    monkeypatch.setattr(learning, "prediction_blocked", REAL_PREDICTION_BLOCKED)
    now = datetime(2026, 12, 17, 19, 30, tzinfo=notify.ET)              # Thursday evening
    dash = {**DASH, "technicals": {**DASH["technicals"], "straddle": {
        "expiry": "2026-12-18", "move": 5.1, "move_pct": 0.75, "range": [675.15, 685.35]}}}
    _, msg, _ = notify.compose(dash, now=now)
    assert "Expected range" not in msg and "Dec 18" not in msg
    assert "Market closed – these are today's final numbers" in msg


def test_no_automatic_notification_after_the_close(monkeypatch):
    monkeypatch.setattr(main.learning, "prediction_blocked", lambda now: "closed")
    monkeypatch.setattr(main, "build_dashboard", lambda: pytest.fail("not needed"))
    user_settings.update({"notify_topic": "spydesk-abc123", "notify_when": "every"})
    assert asyncio.run(main.notify_after_scan({"target_date": "x"})) is False


def test_a_0dte_range_says_today():
    from datetime import datetime
    now = datetime(2026, 12, 18, 9, 0, tzinfo=notify.ET)
    line = notify.range_line({"expiry": "2026-12-18", "move": 3.0, "move_pct": 0.44, "range": [677.0, 683.0]}, now)
    assert line == "Expected range by today's (Fri Dec 18) close: 677.00–683.00 (±$3.00, ±0.44%)"
    assert notify.price_line({"price": 680.0, "change_pct": None}) == "SPY 680.00"


def test_send_posts_to_the_topic(monkeypatch):
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"{}"

    def fake_urlopen(req, timeout):
        seen.update(url=req.full_url, body=req.data.decode(), headers=dict(req.headers))
        return Resp()
    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_urlopen)
    notify.send("spydesk-abc123", "SPY +34 Bullish – Morning scan", "Close forecast: ▲ +0.42% → 683.12")
    assert seen["url"] == "https://ntfy.sh/spydesk-abc123"
    assert seen["headers"]["Title"] == "SPY +34 Bullish - Morning scan"   # headers are plain text
    assert "▲" in seen["body"]
    with pytest.raises(ValueError):
        notify.send("bad topic!", "t", "m")


@pytest.mark.parametrize("when, first, score, label, expect", [
    ("first", True, 30, "Bullish", True),
    ("first", False, 80, "Strong Bullish", False),     # later scans: only the morning one
    ("changes", False, 45, "Bullish", False),          # +11 since the morning: not enough
    ("changes", False, 55, "Bullish", True),           # +21
    ("changes", False, 15, "Neutral", True),           # label changed
    ("every", False, 34, "Bullish", True),
])
def test_when_to_send(when, first, score, label, expect):
    notify.remember(34, "Bullish", "2026-12-17")
    if first:
        storage.save(notify.STATE_KEY, {})            # nothing sent yet today
    assert notify.should_send(when, first, score, label, "2026-12-17") is expect


def test_after_a_scan_the_morning_notification_is_sent_once(monkeypatch):
    sent = []
    monkeypatch.setattr(main, "build_dashboard", lambda: DASH)
    monkeypatch.setattr(notify, "send", lambda topic, title, msg, tags="", priority=3: sent.append((topic, title)))
    user_settings.update({"notify_topic": "spydesk-abc123", "notify_when": "first"})
    assert asyncio.run(main.notify_after_scan({"target_date": "x"}))          # the day's first (saved) scan
    assert not asyncio.run(main.notify_after_scan({"kept": True}))            # a later scan
    assert len(sent) == 1 and sent[0][0] == "spydesk-abc123" and sent[0][1].endswith("SPY +34 Bullish (Morning scan)")
    assert "SPY +34" in main.notify_state["last_title"]


def test_a_failed_notification_doesnt_break_anything(monkeypatch):
    monkeypatch.setattr(main, "build_dashboard", lambda: DASH)

    def offline(*a, **k):
        raise OSError("no internet")
    monkeypatch.setattr(notify, "send", offline)
    user_settings.update({"notify_topic": "spydesk-abc123"})
    assert asyncio.run(main.notify_after_scan({"target_date": "x"})) is False
    assert "no internet" in main.notify_state["error"]


def test_no_topic_no_notification(monkeypatch):
    monkeypatch.setattr(main, "build_dashboard", lambda: pytest.fail("not needed"))
    assert asyncio.run(main.notify_after_scan({})) is False


def test_settings_and_test_button(monkeypatch):
    c = TestClient(main.app)
    assert c.put("/api/settings", json={"notify_topic": "my phone"}).status_code == 400
    assert c.put("/api/settings", json={"notify_when": "hourly"}).status_code == 400
    topic = c.get("/api/notify/new-topic").json()["topic"]
    assert notify.TOPIC_RE.match(topic) and len(topic) >= 16
    body = c.put("/api/settings", json={"notify_topic": topic}).json()
    assert body["notify_topic"] == topic and "every" in body["notify_choices"]
    sent = []
    monkeypatch.setattr(main, "build_dashboard", lambda: DASH)
    monkeypatch.setattr(notify, "send", lambda topic, title, msg, tags="", priority=3: sent.append(title))
    assert c.post("/api/notify/test", json={"topic": topic}).json()["sent"]
    assert len(sent) == 1 and sent[0].endswith("SPY +34 Bullish (Test)")
    assert c.post("/api/notify/test", json={"topic": "x"}).status_code == 400


def test_a_phone_number_is_refused_with_a_plain_explanation(monkeypatch):
    assert "phone number" in notify.topic_problem("(555) 123-4567")
    assert "phone number" in notify.topic_problem("5551234567")
    assert notify.topic_problem("spydesk-abc123") is None
    c = TestClient(main.app)
    r = c.put("/api/settings", json={"notify_topic": "5551234567"})
    assert r.status_code == 400 and "Make one up" in r.json()["detail"]
    monkeypatch.setattr(main, "build_dashboard", lambda: DASH)
    monkeypatch.setattr(notify, "send", lambda *a, **k: None)
    assert c.post("/api/notify/test", json={"topic": "spydesk-abc123"}).json()["url"] == "https://ntfy.sh/spydesk-abc123"


@pytest.mark.parametrize("typed", ["ntfy.sh/TradingPlatform", "https://ntfy.sh/TradingPlatform", " ntfy.sh/TradingPlatform/ ",
                                   "TradingPlatform"])
def test_the_ntfy_address_is_reduced_to_the_topic_name(typed):
    assert notify.normalize_topic(typed) == "TradingPlatform"
    assert user_settings.update({"notify_topic": typed})["notify_topic"] == "TradingPlatform"
