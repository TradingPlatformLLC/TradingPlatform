"""The day's final grade, explained, and sent to the phone.

When a day's prediction is graded after the close, the phone gets one notification with the date,
SPY's close, the morning's guess (the close forecast and the day score), whether it was right, and
why. The "why" is built from what the grading already knows:

  - which inputs (news categories, charts) took a side and were right or wrong about the move after
    the scan,
  - how much SPY had already moved before the scan (a reaction the prediction can't take credit for),
  - news that came out after the scan (scored at the final grade as "surprise" news),
  - how the later scans of the day (checkpoints) changed the score.

The local AI turns those facts into two or three plain sentences; if it's not available, the facts
are written out by rule. The explanation is also saved with the day (Score History shows it).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from . import storage
from .categories import CATEGORY_BY_KEY

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
SENT_KEY = "grade_notify"
RECENT_DAYS = 3        # only days graded in the last few days are sent (no flood of old days)
SIDE_MIN = 20
AI_TIMEOUT = 180
ARROW = {"up": "▲", "down": "▼", "flat": "■"}


def _signed(x: float) -> str:
    r = round(x)
    return f"{'+' if r > 0 else '-' if r < 0 else ''}{abs(r)}"


def _pct(x: float) -> str:
    return f"{x:+.2f}%"


def _day(d: str) -> str:
    return f"{date.fromisoformat(d):%a %b %d}"


def verdict(rec: dict) -> bool | None:
    """Was the day's call right? The close forecast when there is one, else the day score."""
    r = (rec.get("forecast") or {}).get("result")
    if r:
        return bool(r["direction_hit"])
    oc = rec.get("outcome")
    return bool(oc["direction_hit"]) if oc else None


def ready(rec: dict) -> bool:
    """Graded enough to send: the close forecast has its result (or, without one, the day score)."""
    return bool((rec.get("forecast") or {}).get("result") or (not rec.get("forecast") and rec.get("outcome")))


def _input_name(key: str) -> str:
    kind, _, k = key.partition(":")
    if kind == "cat":
        return CATEGORY_BY_KEY[k].name if k in CATEGORY_BY_KEY else k
    if kind == "chart":
        return {"1d": "1 Day chart", "5d": "1 Week chart", "120": "120 Sessions chart"}.get(k, k)
    if kind == "part":
        return k.replace("_", " ").capitalize()
    return {"news": "News overall", "tech": "Charts overall"}.get(key, key)


def facts(rec: dict) -> dict:
    """What the grading knows about the day, as short plain lines (for the AI and the rule text)."""
    from .learning import component_grades

    fc, oc = rec.get("forecast") or {}, rec.get("outcome") or {}
    r = fc.get("result") or {}
    actual = r.get("actual_pct", oc.get("return_pct"))
    grades = rec.get("component_grades") or component_grades(rec)
    picks = [(k, g) for k, g in grades.items() if g.get("side") and g.get("hit") is not None
             and (k.startswith("cat:") or k.startswith("chart:"))]
    right = sorted((x for x in picks if x[1]["hit"]), key=lambda x: -abs(x[1]["score"]))[:3]
    wrong = sorted((x for x in picks if not x[1]["hit"]), key=lambda x: -abs(x[1]["score"]))[:3]
    a = oc.get("after_scan") or {}
    s = rec.get("surprise") or {}
    surprise = s if s.get("status") == "scored" and abs(s.get("score") or 0) >= SIDE_MIN else None
    cps = [c for c in rec.get("checkpoints") or [] if c.get("overall") is not None]
    return {
        "date": rec["target_date"], "scanned_at": rec.get("scanned_at"),
        "guess_dir": fc.get("direction"), "guess_pct": fc.get("change_pct"), "guess_close": fc.get("close"),
        "range": fc.get("range"), "prob_up": fc.get("prob_up"), "drivers": fc.get("drivers") or [],
        "risks": fc.get("risks") or [],
        "score": rec.get("overall"), "label": rec.get("label"), "news": rec.get("news_score"),
        "charts": rec.get("tech_mix_score", rec.get("tech_score")),
        "close": r.get("close", oc.get("close")), "actual_pct": actual, "actual_dir": r.get("actual_direction"),
        "forecast_hit": r.get("direction_hit"), "in_range": r.get("in_range"), "miss_pct": r.get("miss_pct"),
        "score_hit": oc.get("direction_hit"), "actual_score": oc.get("judged_score", oc.get("actual_score")),
        "horizon": oc.get("horizon") or rec.get("horizon"),
        "known_pct": a.get("known_pct"), "after_pct": a.get("return_pct"),
        "right": [(_input_name(k), g["score"]) for k, g in right],
        "wrong": [(_input_name(k), g["score"]) for k, g in wrong],
        "surprise": {"score": surprise["score"], "headline": surprise.get("headline") or ""} if surprise else None,
        "later_news": len(rec.get("later_news") or []),
        "checkpoints": [(c["scanned_at"], c["overall"]) for c in cps],
    }


def _list(xs) -> str:
    return " and ".join(f"{n} ({_signed(s)})" for n, s in xs) if len(xs) <= 2 else \
        ", ".join(f"{n} ({_signed(s)})" for n, s in xs[:-1]) + f" and {xs[-1][0]} ({_signed(xs[-1][1])})"


def rule_text(f: dict, ok: bool | None) -> str:
    """The explanation written out by rule (when the AI isn't available)."""
    if f["actual_pct"] is None:
        return ""
    move = "rose" if f["actual_pct"] > 0 else "fell" if f["actual_pct"] < 0 else "was unchanged"
    out = []
    call = f["guess_dir"] or ("up" if (f["score"] or 0) > 0 else "down" if (f["score"] or 0) < 0 else "flat")
    if ok is False and call == "flat":
        out.append(f"The call was for a flat day, but SPY {move} {abs(f['actual_pct']):.2f}%.")
        if f["right"]:
            out.append(f"{_list(f['right'])} pointed the right way.")
    elif ok is False and f["actual_dir"] == "flat":
        out.append(f"SPY barely moved ({_pct(f['actual_pct'])}) and ended just on the wrong side of the {call} call.")
    elif ok and f["right"]:
        out.append(f"The {call} call was backed by {_list(f['right'])}, and SPY {move} {abs(f['actual_pct']):.2f}%.")
    elif ok is False and f["wrong"]:
        out.append(f"The {call} call leaned on {_list(f['wrong'])}, but SPY {move} {abs(f['actual_pct']):.2f}%.")
        if f["right"]:
            out.append(f"{_list(f['right'])} pointed the right way.")
    elif ok is not None:
        out.append(f"SPY {move} {abs(f['actual_pct']):.2f}%; no input took a strong side.")
    if f["surprise"]:
        s = f["surprise"]
        out.append(f"News after the scan (scored {_signed(s['score'])}) moved the market"
                   + (f": {s['headline']}" if s["headline"] else "") + ".")
    if f["known_pct"] and abs(f["known_pct"]) >= 0.3:
        out.append(f"SPY had already moved {_pct(f['known_pct'])} before the scan; the grade counts only the move after it.")
    if f["checkpoints"]:
        last_at, last = f["checkpoints"][-1]
        if f["score"] is not None and abs(last - f["score"]) >= 20:
            when = datetime.fromisoformat(last_at).astimezone(ET).strftime("%I:%M %p").lstrip("0")
            out.append(f"Later scans saw it change: the score was {_signed(last)} by {when} ET.")
    return " ".join(out)


class Review(BaseModel):
    why: str = Field(description="2-3 plain sentences: why the day's call was right or wrong, from the facts only")


SYSTEM = ("You review one day's SPY prediction after the close for a part-time options trader. "
          "Explain in 2-3 short plain sentences why the call was right or wrong, using ONLY the facts given: "
          "which inputs pointed the right way, news after the scan, and any move SPY made before the scan. "
          "No advice, no hedging words, no new facts. Reply with JSON only.")


def _prompt(f: dict, ok: bool | None) -> str:
    lines = [f"Day: {_day(f['date'])}. Verdict: {'RIGHT' if ok else 'WRONG' if ok is False else 'not graded'}."]
    if f["guess_pct"] is not None:
        lines.append(f"Morning close forecast: {f['guess_dir']} {_pct(f['guess_pct'])} to {f['guess_close']} "
                     f"(range {f['range'][0]}-{f['range'][1]}); its drivers: {'; '.join(f['drivers']) or 'none listed'}; "
                     f"risks it named: {'; '.join(f['risks']) or 'none'}.")
    lines.append(f"Day score {_signed(f['score'] or 0)} ({f['label']}): news {_signed(f['news'] or 0)}, charts {_signed(f['charts'] or 0)}.")
    lines.append(f"Actual: SPY closed {f['close']} ({_pct(f['actual_pct'])}).")
    if f["known_pct"] is not None:
        lines.append(f"SPY had moved {_pct(f['known_pct'])} before the scan; {_pct(f['after_pct'] or 0)} after it.")
    lines.append("Inputs that were right: " + (_list(f["right"]) if f["right"] else "none") + ".")
    lines.append("Inputs that were wrong: " + (_list(f["wrong"]) if f["wrong"] else "none") + ".")
    if f["surprise"]:
        lines.append(f"News after the scan scored {_signed(f['surprise']['score'])}: {f['surprise']['headline']}")
    elif f["later_news"]:
        lines.append(f"{f['later_news']} headlines came out after the scan, none market-moving.")
    if f["checkpoints"]:
        lines.append("Later scans' scores: " + ", ".join(
            f"{datetime.fromisoformat(t).astimezone(ET):%I:%M %p} {_signed(s)}" for t, s in f["checkpoints"]) + ".")
    return "\n".join(lines)


async def explain(rec: dict) -> dict:
    """{"text", "by": "ai" | "rules"}: why the day's call was right or wrong."""
    from . import llm

    f, ok = facts(rec), verdict(rec)
    try:
        r = await asyncio.wait_for(llm.structured(SYSTEM, _prompt(f, ok), Review), AI_TIMEOUT)
        text = " ".join(r.why.split())
        if len(text) >= 20:
            return {"text": text[:600], "by": "ai"}
    except Exception as exc:
        log.info("the AI review of %s wasn't available (%s); using the rule text", rec["target_date"], exc)
    return {"text": rule_text(f, ok), "by": "rules"}


def compose(rec: dict, review: dict | None) -> tuple[str, str, str]:
    """(title, message, tags) for the phone."""
    f, ok = facts(rec), verdict(rec)
    mark = "RIGHT" if ok else "WRONG" if ok is False else "GRADED"
    title = f"Final grade {_day(f['date'])}: {mark} - SPY {_pct(f['actual_pct'])}" if f["actual_pct"] is not None \
        else f"Final grade {_day(f['date'])}: {mark}"
    lines = [f"{_day(f['date'])} close: SPY {f['close']:.2f} ({_pct(f['actual_pct'])})" if f["close"] else _day(f["date"])]
    when = ""
    if f["scanned_at"]:
        when = datetime.fromisoformat(f["scanned_at"]).astimezone(ET).strftime(" (%I:%M %p ET)").replace("(0", "(")
    if f["guess_pct"] is not None:
        lines.append(f"Guess{when}: {ARROW.get(f['guess_dir'], '')} {f['guess_dir']} {_pct(f['guess_pct'])} -> "
                     f"{f['guess_close']:.2f}, range {f['range'][0]:.2f}-{f['range'][1]:.2f}")
        lines.append("Forecast: " + ("direction right" if f["forecast_hit"] else "direction wrong")
                     + (" · closed inside the range" if f["in_range"] else " · closed outside the range")
                     + f" · missed by {abs(f['miss_pct']):.2f}%")
    lines.append(f"Day score: {_signed(f['score'] or 0)} {f['label']}"
                 + (f" vs actual {_signed(f['actual_score'])} - {'right' if f['score_hit'] else 'wrong'}"
                    if f["actual_score"] is not None else " (graded over 5 days)" if f["horizon"] == "weekly" else ""))
    if review and review.get("text"):
        lines.append(f"Why: {review['text']}")
    tags = "white_check_mark" if ok else "x" if ok is False else "bar_chart"
    return title, "\n".join(lines), tags


def to_send(preds: list[dict], now: datetime | None = None) -> list[dict]:
    """Graded days from the last few days that haven't been sent yet, oldest first."""
    now = now or datetime.now(ET)
    sent = set((storage.load(SENT_KEY) or {}).get("sent", []))
    oldest = (now.date() - timedelta(days=RECENT_DAYS)).isoformat()
    return [p for p in sorted(preds, key=lambda p: p["target_date"])
            if p["target_date"] >= oldest and p["target_date"] not in sent and ready(p)]


def mark_sent(day: str) -> None:
    st = storage.load(SENT_KEY) or {}
    st["sent"] = sorted(set(st.get("sent", [])) | {day})[-60:]
    storage.save(SENT_KEY, st)
