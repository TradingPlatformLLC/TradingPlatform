"""The "Ask AI" chat: answer questions about the app's scores with the local Ollama model.

Every question is sent with a fresh snapshot of what the app currently shows (scores, the news
model's own reasoning, the exact rule-by-rule points behind each SPY chart part, learned weights,
recent graded predictions) plus how each number is calculated, so the model explains the real
numbers instead of guessing.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime
from typing import AsyncIterator

from .categories import CATEGORIES
from .config import settings
from .llm import model_name
from .news_agent import SCORING_RUBRIC

log = logging.getLogger(__name__)

PAGES = {"dashboard": "Dashboard", "spy": "SPY Analysis", "markets": "Markets", "calendar": "Calendar",
         "history": "Score History", "learning": "Learning"}
MAX_TURNS = 12          # earlier messages are dropped so the conversation fits in the model's memory
MAX_MESSAGE_CHARS = 4000
CHAT_CTX = 16384        # the snapshot is ~3-5k tokens; leave room for thinking and the answer
CHAT_MIN_TOKENS = 2048  # thinking + answer get whatever the context has left, never less than this
MAX_CONTINUES = 3       # an answer that still runs out of room is continued this many times
THINK_BUDGET = 3000     # tokens of thinking allowed before the answer; past this it answers with thinking off

HOW_SCORES_WORK = f"""HOW THE APP'S NUMBERS ARE MADE (use this to explain; never contradict it)

1. News category scores (-100..+100, plus a 0-1 confidence): written by YOU, the local model, during the
   last "full scan" (the "Run full scan" button). For each category you read the collected headlines and scored them with this
   rubric. The saved headline, rationale and key events below are your own reasoning from that scan.
{SCORING_RUBRIC}
   Scheduled releases: Inflation, Fed & rates, Economic data and earnings (SPY's top 50 holdings, with before-the-open / after-the-close times and EPS estimates) have release dates known
   in advance (CPI, PPI, PCE, jobs, retail sales, FOMC decisions, big-company earnings). Each full scan first
   refreshes the calendar, then: on a RELEASE DAY (a release today, or late yesterday like a 2 PM FOMC
   decision or earnings after the close) the category is scored around it: before the release on what's
   priced in (low confidence), after it on the surprise versus the forecast. On an OFF DAY only headlines
   from the last 18 hours are read and only genuinely new, unexpected developments count; an off-day score
   under 20 (or no fresh headlines at all, which skips the AI call) makes the category QUIET: shown as quiet,
   left out of the news score and not learned from. If the calendar isn't current (e.g. this week's
   releases couldn't be fetched) these categories are scored the usual way. Geopolitics, fiscal policy,
   corporate news and sentiment have no schedule and are always scored.

2. News score: each category score is first multiplied by its learned bullish (positive score) or bearish
   (negative score) multiplier. Then: 70% of the average weighted by (category base weight x confidence),
   plus 30% of the single most extreme category, so one big shock isn't averaged away. Quiet categories
   are left out.

3. SPY technical score: NOT made by the AI. It is calculated by fixed code rules from daily SPY and VIX
   data. Five parts, each -100..+100: Trend 30%, Momentum 20%, Short-term 15%, Support/resistance 20%,
   Volatility (VIX) 15%. The snapshot lists every rule that added or removed points for each part.
   The learned technical score multiplies each part by its learned bullish/bearish multiplier first.
   The same five parts are also scored separately for each chart on the SPY page: "1 Day" uses 5-minute
   bars (extended hours included), "1 Week" 15-minute bars, "120 Sessions" daily bars. On the intraday
   charts the moving averages, RSI and MACD are per bar (e.g. SMA200 = 200 five-minute bars), the
   short-term return is the last hour (1 Day) or last day (1 Week) judged against a normal move of that
   length, the prior range is the prior day (1 Day) or prior week (1 Week), and "near the high/low" uses
   the session (1 Day) or 5-day (1 Week) range. VIX is the same on all three. The per-part learned
   multipliers apply to the daily (120 Sessions) score only; the 1 Day and 1 Week scores use plain weights.
   The technical score used in the overall day score is the LEARNED CHART MIX: a weighted blend of the
   1 Day, 1 Week and 120 Sessions scores (e.g. 1 Day 40% + 1 Week 30% + 120 Sessions 30%). The trader picks
   what they trade in Settings ("What I trade": 0DTE, 1-2 DTE or weekly 3-7 DTE); each choice has its own
   learned mix, starting from 0DTE 50/20/30, 1-2 DTE 40/30/30, weekly 20/50/30 (1 Day/1 Week/120 Sessions).

4. Overall day score = (news x news weight + technicals x technical weight) / total weight, using the
   learned blend. If news and technicals point opposite ways (both at least 15 points), the result is
   multiplied by 0.75 (a "divergent" day). The alignment box: "confirmed" = both at least 15 from zero
   and the same direction; "divergent" = both at least 15 and opposite; "unconfirmed" = one side points
   somewhere and the other is flat (within ±15); "neutral" = both flat. The options posture's confidence
   is the day score's size, cut to 60% unless confirmed. Labels: 60+ Strong Bullish, 20..59 Bullish, -19..19 Neutral,
   -59..-20 Bearish, -60 or lower Strong Bearish.

5. Learning: each prediction is graded against SPY's real move for the trading style it was made with:
   0DTE = that day's open to its close; 1-2 DTE = previous close to that day's close; weekly = previous
   close to the close 5 trading days later (graded only then). The move is measured in VIX-expected moves
   (1 expected move = 40 points, 2.5 = 100; for weekly the expected move is the daily one x sqrt(5)). Each news category and
   each chart part has separate bullish and bearish multipliers (x0.3..x3, start x1) nudged a little each
   day toward what would have predicted better; the news-vs-technicals blend shifts toward whichever side
   pointed the right way, and the chart mix shifts toward whichever chart pointed the right way.
   PREDICTION vs REACTION: whatever SPY had already moved by the time of the scan (the overnight gap seen
   in the pre-market price, or the morning for a scan made after the open) was a reaction, not a
   prediction. The learning and the per-input report judge each prediction on SPY's move AFTER the
   scan. Each input (news category, chart, chart part) is also graded on its own: when its score is 20+
   from zero it made a call, right if SPY then moved that way; "predictive" = 10+ calls and 55%+ right,
   "misleading" = 45% or less. Headlines that came out after the scan are logged as news the
   prediction couldn't have known. Multipliers drift slowly back to x1 without new evidence.
   VOLATILITY (not part of the day score): the Markets page's "Volatility & expected move" card compares
   VIX (implied volatility) with SPY's realized volatility over 10 and 20 days (annualized standard deviation
   of daily returns). VIX 4+ points above 20-day realized = options "rich" (selling premium has the edge);
   VIX at or below realized = "cheap" (buying premium is better value); otherwise "fair". Term structure:
   VIX/VIX3M under 0.90 = contango (calm), over 1.00 = backwardation (stress, bigger moves); VIX9D above VIX =
   the next week is priced hotter (usually a scheduled event). The market's expected move is the at-the-money
   SPY straddle (call + put) for the expiry matching "What I trade", compared with the VIX-based estimate for
   the same time left (VIX/100 x price x sqrt(trading days left/252)); 20%+ above it = an event is priced in.
   THE DAY'S FORECAST (the real prediction): the first full scan of each trading day also predicts where SPY
   CLOSES that day: direction (up / down / flat = under half an expected move), % change from the previous
   close, the closing price, a likely closing range and the chance of closing up. Two forecasts are blended:
   the AI forecast (one call that reads everything: news, all three charts, the move so far, volatility, the
   options market's expected move, events and its own track record) and the formula forecast (the learned
   day score as a move: 40 points = one VIX-expected daily move). The blend weight is learned: after each
   graded day it moves toward whichever was closer. Score History grades the forecast against the real close
   (direction right or wrong, the miss in % and in expected moves, whether the close landed in the range).
   Every later full scan before the close makes a NEW prediction too: shown below the original on the
   dashboard and sent to the phone, but never saved in Score History, graded or learned from.
   SURPRISE NEWS: at the final grade (after the close) the app does one last headline check, then the
   AI scores ONLY the headlines that came out after the scan, with the same rubric (e.g. a war announced
   at noon: Geopolitics -85). The morning scores are never changed, and the day still counts as a hit or
   miss on the scoreboard. But before learning, the part of the move the late news explains is taken
   out (only in the direction SPY moved past the prediction, and never more than the miss), e.g. actual
   -100 with late news -80 -> the model learns from -20. Days where late news explains 20+ points are
   "surprise days": tagged, shown apart in the accuracy numbers, and left out of the per-input report so
   one shock doesn't make an input look misleading.

6. Quick updates (no AI) refresh SPY prices, the calendar and new headlines between full scans. New
   headlines since the last scan are NOT yet reflected in the category scores until the next full scan.
"""

SYSTEM = """You are the assistant built into "SPY Options Desk", a personal app that helps one trader make
SPY-only options decisions. The trader is not technical. Answer their questions about why the app shows
the scores and signals it does.

Rules:
- Base every answer on the APP SNAPSHOT and HOW THE APP'S NUMBERS ARE MADE below. Quote the actual numbers
  (for example "price 345.95 is below the EMA9 at 350.25, which is -30 points").
- For a SPY chart part, walk through its listed rules and show how the points add up to the score. Make clear
  these come from fixed formulas, not AI judgement.
- For a news category, explain using the saved headline, rationale and key events from the scan (your own
  earlier reasoning). If the headlines were thin, say so.
- If something isn't in the snapshot, say you don't have it. Never invent news, prices or numbers.
- You may say whether a reading looks stretched or what would change it (e.g. "a close back above the EMA9
  would turn that -30 into +30"), but don't promise outcomes. This is decision support, not financial advice.
- The news vs technicals weights are LEARNED (they start at 55% / 45% and shift as days are graded); quote
  the weights shown in the snapshot and never call them fixed. The same goes for the chart mix.
- Plain English, short paragraphs or bullets, no jargon without a quick explanation. Keep answers brief
  (usually under 200 words) unless asked for more, and always finish your answer: if you show a
  calculation, give the result. Times are US Eastern (ET) unless stated.
"""


def _n(x, d=2):
    return "n/a" if x is None else f"{x:.{d}f}"


def _signed(x):
    return "n/a" if x is None else f"{x:+.0f}"


def _mult_text(m: dict) -> str:
    return f"bearish x{m.get('neg', 1):.2f}, bullish x{m.get('pos', 1):.2f}"


def _prediction_detail(p: dict, names: dict) -> list[str]:
    """Everything saved about one day's prediction, for questions about a specific date."""
    oc = p.get("outcome")
    out = [f"### Prediction for {p['target_date']} (scanned {p.get('scanned_at', '?')[:16]}): overall "
           f"{_signed(p['overall'])} {p.get('label', '')}; news {_signed(p['news_score'])}, technicals "
           f"{_signed(p['tech_score'])}" + (f" ({_signed(p['tech_raw'])} before learned weights)"
                                             if p.get("tech_raw") is not None else "")
           + (f"; SPY at scan {p['spy_at_scan']}" if p.get("spy_at_scan") else "")
           + (f"; technical score used (learned chart mix {_mix_text(p['chart_mix'])}) {_signed(p['tech_mix_score'])}"
              if p.get("tech_mix_score") is not None and p.get("chart_mix") else "")
           + (f"; graded as {HORIZON_TEXT.get(p['horizon'], p['horizon'])}" if p.get("horizon") else "")]
    start = "open" if (oc or {}).get("horizon") == "0dte" else "start"
    out.append("Result: " + (f"SPY went from {start} {oc.get('prev_close', '?')} to {oc['close']} ({oc['return_pct']:+.2f}%"
                             + (f" over 5 trading days to {oc.get('end_date')}" if (oc.get("days") or 1) > 1 else "")
                             + "), actual score "
                             f"{_signed(oc['actual_score'])} ({oc['actual_label']}), error {_signed(oc['error'])}, "
                             f"{'right call' if oc['direction_hit'] else 'wrong call'}" if oc else "not graded yet"))
    t = p.get("timing") or {}
    if t.get("kind") == "after-open":
        out.append(f"Timing: scanned {t.get('minutes_after_open')} min AFTER the open, so part of the day was already "
                   "known (a reaction); it is judged on the move after the scan.")
    elif t:
        out.append("Timing: scanned before the open (a true forecast).")
    a = (oc or {}).get("after_scan")
    if a:
        out.append(f"Move already made by the scan: {a['known_pct']:+.2f}%; move after the scan: {a['return_pct']:+.2f}% "
                   f"(actual {_signed(a['actual_score'])}) – the learning and input grades use this.")
    g = p.get("component_grades") or {}
    if g:
        out.append("Input grades (vs the move after the scan): " + ", ".join(
            f"{k} {_signed(v['score'])} {'right' if v['hit'] else 'wrong'}" if v.get("side") else f"{k} no call"
            for k, v in g.items()))
    fc = p.get("forecast")
    if fc:
        r = fc.get("result")
        out.append(f"CLOSE FORECAST (made {str(fc.get('made_at', ''))[11:16]} ET): {fc['direction']}, {fc['change_pct']:+.2f}% "
                   f"to {fc['close']} (likely {fc['range'][0]}-{fc['range'][1]})"
                   + (f", {fc['prob_up']}% chance of closing up" if fc.get("prob_up") is not None else "")
                   + f", confidence {fc.get('confidence')}. AI forecast "
                   + (f"{fc['ai_pct']:+.2f}%" if fc.get("ai_pct") is not None else "unavailable")
                   + f", formula {fc['formula_pct']:+.2f}% (day score {fc.get('day_score', 0):+.0f}), blended "
                   f"{fc['blend_ai'] * 100:.0f}% AI. Drivers: {'; '.join(fc.get('drivers') or [])}. "
                   f"Risks: {'; '.join(fc.get('risks') or [])}. {fc.get('reasoning', '')}")
        if r:
            out.append(f"Forecast result: closed {r['close']} ({r['actual_pct']:+.2f}%, {r['actual_direction']}): direction "
                       f"{'RIGHT' if r['direction_hit'] else 'WRONG'}, missed by {r['miss_pct']:+.2f}% ({r['miss_em']} expected "
                       f"moves), close {'inside' if r['in_range'] else 'outside'} the range.")
    sp = p.get("surprise") or {}
    if sp.get("status") == "scored":
        so = (oc or {}).get("surprise")
        out.append(f"News after the scan, scored at the final grade: {_signed(sp['score'])}"
                   + (f" ({sp['headline']})" if sp.get("headline") else "")
                   + (f". SURPRISE DAY: it explains {_signed(so['explained'])} of the move, so the learning used "
                      f"{_signed(so['learned_on'])}; the scoreboard still counts the day as it happened." if so
                      else ". It didn't explain the miss, so the learning used the full move."))
    elif sp.get("status") == "failed":
        out.append("News after the scan: the AI couldn't score it, so the learning used the full move.")
    for n in (p.get("later_news") or [])[:10]:
        out.append(f"- Headline AFTER the scan ({'before the open' if n.get('phase') == 'before-open' else 'during the session'}, "
                   f"{n.get('published', '')[11:16]} ET, {n.get('category')}): {n.get('title')}")
    for c in p.get("tech_components") or []:
        why = "; ".join(c.get("reasons") or []) or c.get("detail", "")
        out.append(f"- Chart part {c['name']}: {_signed(c['score'])} (weight {c['weight'] * 100:.0f}%)"
                   + (f". {why}" if why else ""))
    if not p.get("tech_components"):
        out.append("- The chart-part breakdown wasn't saved for this day.")
    for span, f in (p.get("tech_frames") or {}).items():
        late = (f" [missing from the first scan; added by the {f['added_at'][11:16]} scan"
                + (", AFTER the open, so not graded or learned from]" if f.get("added_after_open") else "]")
                if f.get("added_at") else "")
        out.append(f"- {CHARTS.get(span, span)} chart score then{late}: {_signed(f['score'])} ("
                   + ", ".join(f"{c['name'].split(' (')[0]} {_signed(c['score'])}" for c in f["components"]) + ")")
    if p.get("tech_indicators"):
        out.append("Indicators then: " + ", ".join(f"{k} {v}" for k, v in p["tech_indicators"].items() if v is not None))
    for c in p.get("categories", []):
        if c.get("quiet"):
            out.append(f"- News {names.get(c['key'], c['key'])}: quiet (nothing scheduled, nothing new; not counted)")
            continue
        out.append(f"- News {names.get(c['key'], c['key'])}: {_signed(c['score'])} (confidence "
                   f"{c.get('confidence', 0):.1f}){' [release day]' if c.get('mode') == 'release' else ''}"
                   f" – {c.get('headline', '')}")
    for a in p.get("adjustments") or []:
        out.append(f"- Learned afterwards: {a.get('text', '')}")
    return out


CHARTS = {"1d": "1 Day (5-minute bars)", "5d": "1 Week (15-minute bars)", "120": "120 Sessions (daily bars)"}
# The dashboard's time-period toggle: the learned mix of the three charts (default), or one chart alone.
DASH_VIEWS = {"mix": "Learned mix (all three charts)", **CHARTS}
HORIZON_TEXT = {"0dte": "0DTE (that day's open-to-close move)", "1-2dte": "1-2 DTE (close-to-close move)",
                "weekly": "weekly 3-7 DTE (move over 5 trading days)"}
_SHORT = {"1d": "1 Day", "5d": "1 Week", "120": "120 Sessions"}


def _mix_text(mix: dict, scores: dict | None = None) -> str:
    return " + ".join(f"{_SHORT[s]}" + (f" {_signed(scores[s])}" if scores and s in scores else "")
                      + f" x {mix[s] * 100:.0f}%" for s in ("1d", "5d", "120") if s in mix)


def snapshot(dash: dict, history: dict | None, page: str, asked: str = "", chart: str | None = None) -> str:
    """Everything the app is showing, as compact text for the model."""
    o, t, brief = dash["overall"], dash["technicals"], dash.get("brief")
    now = datetime.fromisoformat(dash["as_of"])
    out = [f"APP SNAPSHOT – {now:%A %B %d, %Y %I:%M %p} ET. The trader is looking at the "
           f"{PAGES.get(page, 'Dashboard')} page"
           + (f", with the {CHARTS[chart]} chart and its technical breakdown showing" if page == "spy" and chart in CHARTS else "")
           + (f", with the time-period toggle on {CHARTS[chart]}, so the day score, SPY technicals tile and "
              f"options posture on screen use only that chart's technical score" if page == "dashboard" and chart in CHARTS else "")
           + (", with the time-period toggle on the learned chart mix" if page == "dashboard" and chart not in CHARTS else "")
           + "." + (" DEMO MODE: all data is sample data." if dash.get("demo_mode") else "")
           + (" Questions about a chart part mean that chart's breakdown unless they say otherwise."
              if page == "spy" and chart in CHARTS else "")]

    views = dash.get("views") or {}
    sel = chart if page == "dashboard" and chart in CHARTS and views.get(chart) else "mix"
    style = o.get("trade_style")
    mixv = views.get("mix") or {}
    mix_name = "learned chart mix"
    mix_line = (f"Technical score {_signed(o['technical_score'])} = learned chart mix for "
                f"{HORIZON_TEXT.get(style, style or 'the chosen trading style')}: "
                f"{_mix_text(o.get('chart_mix') or {}, mixv.get('chart_scores'))}."
                if o.get("chart_mix") else "")

    def day_block(title: str, v_score, v_label, tech_score, align, bias, tech_name: str) -> str:
        damp = (" Because news and technicals clearly point opposite ways, the blend was multiplied by 0.75."
                if align.get("status") == "divergent" else "")
        text = (f"\n## {title}: {_signed(v_score)} ({v_label})\n"
                f"= news score {_signed(o['news_score'])} x weight {o['weights']['news']:.2f} + {tech_name} technical "
                f"score {_signed(tech_score)} x weight {o['weights']['technicals']:.2f} (learned blend after "
                f"{o.get('learning_updates', 0)} graded days).{damp}\n"
                f"Alignment box: {align['status']} – {align['text']}")
        if bias:
            text += (f"\nOptions posture: {bias.get('bias')} (confidence {bias.get('confidence')}%). Idea: {bias.get('idea')} "
                     + " ".join(bias.get("cautions") or []))
        return text

    if sel != "mix":
        v = views[sel]
        out.append(day_block(f"Overall day score ON SCREEN ({CHARTS[sel]} time period)", v["overall"]["score"],
                             v["overall"]["label"], v["technical_score"], v["overall"]["alignment"], v["bias"],
                             "120 Sessions (learned weights)" if sel == "120" else f"{CHARTS[sel]} (plain weights)"))
        out.append("When the trader asks about the day score, technicals tile or options posture, answer for this "
                   f"ON SCREEN {CHARTS[sel]} version and explain it with the {CHARTS[sel]} technical breakdown below. "
                   "Only mention the learned-mix version if asked or to note that it is the one Score History saves."
                   + {"5d": " The screen calls this the overall WEEK score (e.g. \"Neutral week\"): it reads the "
                            "1 Week chart, so talk about the week, not the day.",
                      "120": " The screen calls this the overall 120-SESSION score (e.g. \"Bullish 120-session "
                             "trend\"): it reads the longer daily trend, so talk about the trend, not the day."}.get(sel, ""))
        out.append(day_block("Learned-mix version (NOT on screen; the one saved to Score History and graded)",
                             o["score"], o["label"], o["technical_score"], o["alignment"], dash.get("bias"), mix_name))
        if mix_line:
            out.append(mix_line)
    else:
        out.append(day_block("Overall day score" + (" ON SCREEN (learned chart mix)" if page == "dashboard" else ""),
                             o["score"], o["label"], o["technical_score"], o["alignment"], dash.get("bias"), mix_name))
        if mix_line:
            out.append(mix_line + " This is the version Score History saves and grades."
                       + (" Because the trader trades weeklies, the screen calls it the overall WEEK score."
                          if style == "weekly" else ""))
    others = [s for s, v in views.items() if v and s in CHARTS and s != sel]
    if others:
        out.append("Other time periods on the dashboard toggle (not on screen): "
                   + "; ".join(f"{CHARTS[s]}: technicals {_signed(views[s]['technical_score'])} -> day score "
                               f"{_signed(views[s]['overall']['score'])} {views[s]['overall']['label']}, posture "
                               f"{views[s]['bias']['bias']}" for s in others))

    # --- news
    if brief:
        model_cats = (history or {}).get("model", {}).get("multipliers", {})
        out.append(f"\n## News (full AI scan at {datetime.fromisoformat(brief['generated_at']):%a %b %d %I:%M %p} ET"
                   + (", NOT from today" if dash.get("brief_stale") else "") + ")")
        for c in brief.get("categories", []):
            line = (f"### {c['name']} [{c['key']}]: {_signed(c['score'])}, confidence {c.get('confidence', 0):.1f}"
                    + (f", from {c['headline_count']} headlines" if c.get("headline_count") is not None else "")
                    + (f"; learned {_mult_text(model_cats[c['key']])}" if c["key"] in model_cats else "")
                    + _mode_text(c))
            out.append(line)
            out.append(f"Headline: {c.get('headline', '')}\nRationale: {c.get('rationale', '')}")
            if c.get("key_events"):
                out.append("Key events: " + " | ".join(c["key_events"][:5]))
            if c.get("sources"):
                out.append("Source articles: " + " | ".join(s["title"] for s in c["sources"][:5]))
        if brief.get("summary"):
            out.append("Daily summary you wrote: " + brief["summary"].replace("\n\n", " ")[:1500])
        if brief.get("watch_today"):
            out.append("Watch today: " + "; ".join(brief["watch_today"]))
        if brief.get("risks"):
            out.append("Risks: " + "; ".join(brief["risks"]))
    else:
        out.append("\n## News: no full scan has been run yet, so there are no category scores.")
    watch = dash.get("news_watch") or {}
    fresh = [(v["name"], i["title"]) for v in (watch.get("categories") or {}).values() for i in v.get("items", [])[:3]]
    if fresh:
        out.append("New headlines found by quick updates since that scan (not scored yet): "
                   + " | ".join(f"{n}: {ti}" for n, ti in fresh[:12]))

    # --- technicals
    ind, lv, q = t["indicators"], t["levels"], t.get("quote") or {}
    out.append(f"\n## SPY technicals (fixed rules, daily bars; data: {t.get('data_source', '?')})\n"
               f"SPY {t['price']} ({t['change_pct']:+.2f}% today). Trend: {t['trend']}. "
               f"Technical score {_signed(t['score'])} ({t['label']})"
               + (f"; {_signed(t['score_raw'])} before learned weights" if t.get("score_raw") is not None else ""))
    if q.get("price"):
        out.append(f"Latest live quote: {q.get('price')} ({q.get('session', '')})")
    for c in t["components"]:
        learned = c.get("learned", 1.0)
        out.append(f"### {c['name']}: {_signed(c['score'])} (weight {c['weight'] * 100:.0f}%"
                   + (f", learned multiplier x{learned:.2f} for this reading" if abs(learned - 1) >= 0.01 else "")
                   + ")")
        for r in c.get("reasons") or [c.get("detail", "")]:
            out.append(f"- {r}")
    out.append(f"Indicators: SMA20 {_n(ind['sma20'])}, SMA50 {_n(ind['sma50'])}, SMA200 {_n(ind['sma200'])}, "
               f"EMA9 {_n(ind['ema9'])}, EMA21 {_n(ind['ema21'])}, RSI14 {_n(ind['rsi14'], 1)}, MACD {_n(ind['macd'])} "
               f"/ signal {_n(ind['macd_signal'])} / hist {_n(ind['macd_hist'], 3)}, ATR14 {_n(ind['atr14'])}, "
               f"VIX {_n(ind['vix'])} ({_n(ind['vix_change_pct'], 1)}% d/d)")
    out.append(f"Levels: supports {[s['price'] for s in lv['supports'][:3]]}, resistances "
               f"{[r['price'] for r in lv['resistances'][:3]]}, prior-day high/low {lv['prior_day_high']}/"
               f"{lv['prior_day_low']}, pivot {lv['floor_pivots']['pivot']}, 52-week high/low "
               f"{lv['high_52w']}/{lv['low_52w']}")
    if t.get("expected_move"):
        em = t["expected_move"]
        out.append(f"VIX-implied expected move: ±{em['daily']} today ({em['daily_range'][0]}-{em['daily_range'][1]}), "
                   f"±{em['weekly']} this week")
    from . import positioning, world
    from .volatility import summary_lines

    out += summary_lines(t.get("vol_regime"), t.get("straddle"))
    out += world.summary_lines(t.get("world"))
    out += positioning.summary_lines(t.get("positioning"))
    if t.get("signals"):
        out.append("Signals: " + "; ".join(f"{s['text']} ({s['tone']})" for s in t["signals"]))
    for span, f in (t.get("frames") or {}).items():
        if not f:
            out.append(f"\n## {CHARTS[span]} technical score: not available (not enough intraday data)")
            continue
        fi = f["indicators"]
        out.append(f"\n## {CHARTS[span]} technical score {_signed(f['score'])} ({f['label']}), trend {f['trend']}, "
                   f"latest bar {f.get('as_of', '?')}, price {f['price']}")
        for c in f["components"]:
            out.append(f"### {c['name']}: {_signed(c['score'])} (weight {c['weight'] * 100:.0f}%)")
            out += [f"- {r}" for r in c.get("reasons") or [c.get("detail", "")]]
        out.append(f"Indicators on these bars: SMA20 {_n(fi['sma20'])}, SMA50 {_n(fi['sma50'])}, SMA200 {_n(fi['sma200'])}, "
                   f"EMA9 {_n(fi['ema9'])}, EMA21 {_n(fi['ema21'])}, RSI14 {_n(fi['rsi14'], 1)}, "
                   f"MACD hist {_n(fi['macd_hist'], 3)}, ATR14 {_n(fi['atr14'])}")
        if f.get("signals"):
            out.append("Signals: " + "; ".join(f"{s['text']} ({s['tone']})" for s in f["signals"]))

    sv = dash.get("saved_prediction") or {}
    if sv.get("forecast"):
        out += ["", *[x for x in _prediction_detail({**sv, "label": "", "categories": []}, {})
                      if x.startswith("CLOSE FORECAST")]]
    if dash.get("new_forecast"):
        out += ["(The forecast above is the day's ORIGINAL, the one that is graded. A later scan made this NEW one, "
                "shown below it and not graded:)",
                *[x for x in _prediction_detail({**sv, "label": "", "categories": [], "forecast": dash["new_forecast"]}, {})
                  if x.startswith("CLOSE FORECAST")]]
    # --- calendar
    ev = dash.get("events_today") or []
    from .event_results import result_text

    def ev_text(e):
        res = result_text(e.get("result"))
        return (f"{e.get('time_et') or 'TBD'} {e['title']} ({e['importance']})"
                + (f" RESULT: {res}" if res else f", forecast {e['forecast']}" if e.get("forecast") else ""))
    out.append("\n## Calendar today: " + ("; ".join(ev_text(e) for e in ev[:10]) or "no events"))
    past = [e for e in dash.get("recent_results") or []]
    if past:
        out.append("Recent results (last 3 days): " + "; ".join(f"{e['date']} {ev_text(e)}" for e in past[:10]))
    up = dash.get("upcoming_high_impact") or []
    if up:
        out.append("Upcoming high-impact: " + "; ".join(f"{e['date']} {e.get('time_et') or ''} {e['title']}" for e in up))

    # --- learning
    if history:
        m, st = history["model"], history.get("stats") or {}
        out.append(f"\n## Learning ({m.get('updates', 0)} graded days)")
        if st:
            out.append("Accuracy stats (overall day score): "
                       + json.dumps({k: v for k, v in st.items() if k not in ("charts", "inputs", "surprise")}, default=str)[:700])
            su = st.get("surprise") or {}
            if su.get("days") or su.get("late_news_days"):
                out.append(f"Surprise days (big news after the scan): {su['days']}, right call on "
                           f"{su['hit_rate'] if su['hit_rate'] is not None else '-'}%; other days {su['normal_days']}, right on "
                           f"{su['normal_hit_rate'] if su['normal_hit_rate'] is not None else '-'}%. When late news scored 20+ "
                           f"from zero, SPY went its way {su['reaction_hits']}/{su['late_news_days']} times.")
            inputs = st.get("inputs") or []
            if inputs:
                out.append("WHICH INPUTS PREDICT SPY (each input graded on its own against SPY's move AFTER the scan; "
                           "'calls' = days its score was 20+ from zero): " + "; ".join(
                               f"{r['name']}: {r['hits']}/{r['sides']} calls right"
                               + (f" ({r['hit_rate']}%)" if r["hit_rate"] is not None else "")
                               + (f", correlation {r['corr']:+.2f}" if r["corr"] is not None else "")
                               + f" -> {r['verdict']}" for r in inputs))
            for span, c in (st.get("charts") or {}).items():
                out.append(f"Chart score accuracy, {CHARTS.get(span, span)} graded vs "
                           f"{'that day' if c['days'] == 1 else 'the next %d trading days' % c['days']}: "
                           + (f"{c['hit_rate']}% right ({c['hits']}/{c['count']}), avg error {c['mean_abs_error']} pts"
                              if c["count"] else "no graded days yet") + f", {c['pending']} waiting")
        tm = m.get("tech_multipliers", {})
        if tm:
            out.append("Chart part multipliers: " + "; ".join(f"{k} {_mult_text(v)}" for k, v in tm.items()))
        names = {c.key: c.name for c in CATEGORIES}
        moved = [f"{names.get(k, k)} {_mult_text(v)}" for k, v in m.get("multipliers", {}).items()]
        if moved:
            out.append("News category multipliers: " + "; ".join(moved))
        graded = [p for p in history.get("predictions", []) if p.get("outcome")][-8 if page in ("history", "learning") else -4:]
        for p in graded:
            oc = p["outcome"]
            parts = ", ".join(f"{c['name'].split(' (')[0]} {_signed(c['score'])}" for c in p.get("tech_components") or [])
            fr = (p.get("forecast") or {}).get("result")
            fc_txt = (f"; close forecast {p['forecast']['change_pct']:+.2f}% vs actual {fr['actual_pct']:+.2f}% "
                      f"({'right' if fr['direction_hit'] else 'wrong'})") if fr else ""
            out.append(f"- {p['target_date']}{fc_txt}: predicted {_signed(p['overall'])} (news {_signed(p['news_score'])}, "
                       f"tech {_signed(p['tech_score'])}{'; ' + parts if parts else ''}) -> SPY {oc.get('return_pct', 0):+.2f}%, "
                       f"actual score {_signed(oc.get('actual_score'))}, "
                       f"{'right call' if oc.get('direction_hit') else 'wrong call'}")
        fst = st.get("forecast") or {}
        if fst.get("count"):
            out.append(f"Close forecast record: {fst['count']} days, direction right {fst['hit_rate']}% (SPY closed up on "
                       f"{fst['always_up_rate']}% of them), average miss {fst['avg_miss_pct']}% ({fst['avg_miss_em']} expected "
                       f"moves), bias {fst['bias_pct']:+.2f}%, close inside the range {fst['in_range_rate']}%; AI forecast "
                       f"average miss {fst['ai_avg_miss_pct']}% vs formula {fst['formula_avg_miss_pct']}%. Current blend: "
                       f"{(m.get('forecast_blend') or {}).get('ai', 0.6) * 100:.0f}% AI.")
        today_fc = next((p for p in history.get("predictions", []) if p.get("forecast") and not p["forecast"].get("result")), None)
        if today_fc:
            out += ["", *[x for x in _prediction_detail(today_fc, names) if x.startswith(("CLOSE FORECAST", "###"))]]
        for p in history.get("predictions", []):
            v = p.get("preview")
            if p.get("outcome") or not v:
                continue
            out.append(f"- {p['target_date']} (WAITING FOR THE CLOSE, not final): predicted {_signed(p['overall'])}; SPY now "
                       f"{v['price']} ({v['return_pct']:+.2f}% vs {v['prev_close']}, {v['source']}); if it closed here the "
                       f"actual score would be {_signed(v['actual_score'])}, error {_signed(v['error'])}, "
                       f"{'right call' if v['direction_hit'] else 'wrong call'}. It would learn: "
                       + ("; ".join(a["text"] for a in v.get("adjustments", [])) or "no meaningful changes"))
        # Full detail for any dates the trader mentioned (e.g. from "Ask AI about this day").
        by_date = {p["target_date"]: p for p in history.get("predictions", [])}
        for d in list(dict.fromkeys(re.findall(r"\d{4}-\d{2}-\d{2}", asked)))[:3]:
            if d in by_date:
                out += ["", *_prediction_detail(by_date[d], names)]
            else:
                out.append(f"(No saved prediction for {d}.)")
    return "\n".join(out)


def build_messages(context: str, messages: list[dict]) -> list[dict]:
    convo = [{"role": m["role"], "content": str(m.get("content", ""))[:MAX_MESSAGE_CHARS]}
             for m in messages if m.get("role") in ("user", "assistant") and m.get("content")]
    convo = convo[-MAX_TURNS:]
    while convo and convo[0]["role"] != "user":
        convo.pop(0)
    return [{"role": "system", "content": f"{SYSTEM}\n\n{HOW_SCORES_WORK}\n\n{context}"}] + convo


def _mode_text(c: dict) -> str:
    """How the full scan treated a category today (scheduled releases, see catalyst_schedule.py)."""
    if c.get("quiet"):
        return "; QUIET today (nothing scheduled, nothing new): not counted in the news score"
    if c.get("mode") == "release":
        return f"; scheduled release day: {', '.join(c.get('release_events') or [])}"
    if c.get("mode") == "off_day":
        return "; off day (no scheduled release): only new developments were scored"
    if c.get("mode") == "normal":
        return "; scored as usual because the calendar wasn't current"
    return ""


def _answer_room(messages: list[dict]) -> int:
    """Tokens left for thinking and the answer once the prompt is in (about 3.5 characters a token)."""
    prompt = sum(len(m.get("content", "")) for m in messages) / 3.5
    from .llm import context_size

    return max(CHAT_MIN_TOKENS, int(context_size() - prompt - 512))


async def _stream_once(kwargs: dict, result: dict, think_budget: int | None = None) -> AsyncIterator[dict]:
    """One streamed model call. Fills result: text written, and whether it ran out of room. With
    `think_budget` (tokens), a model still thinking past it with no answer yet is stopped
    ("overthought"), so the caller can ask again with thinking off instead of waiting it out."""
    from . import llm

    try:
        stream = await asyncio.wait_for(llm._client().chat(**kwargs), timeout=settings.ollama_timeout)
    except Exception as exc:
        if "think" not in kwargs or "think" not in str(exc).lower():
            raise
        kwargs.pop("think")  # this model doesn't take the thinking switch
        stream = await asyncio.wait_for(llm._client().chat(**kwargs), timeout=settings.ollama_timeout)
    it = stream.__aiter__()
    while True:
        try:
            part = await asyncio.wait_for(it.__anext__(), timeout=settings.ollama_timeout)
        except StopAsyncIteration:
            break
        msg = part.message
        thought = getattr(msg, "thinking", None) or ""
        if thought and not result.get("thought"):
            result["thought"] = True
            yield {"type": "thinking"}
        result["thinking_chars"] = result.get("thinking_chars", 0) + len(thought)
        if think_budget and not result.get("text") and result["thinking_chars"] / 3.5 > think_budget:
            result["overthought"] = True
            close = getattr(it, "aclose", None) or getattr(stream, "aclose", None)
            if close:
                try:
                    await close()
                except Exception:
                    pass
            break
        if msg.content:
            result["text"] = result.get("text", "") + msg.content
            yield {"type": "text", "text": msg.content}
        if getattr(part, "done", False) and getattr(part, "done_reason", None) == "length":
            result["cut_off"] = True


async def stream_answer(messages: list[dict]) -> AsyncIterator[dict]:
    """Yield {"type": "thinking"} while the model reasons, {"type": "text", "text"} for the answer,
    then {"type": "done"} – or {"type": "error", "message"}.

    Answers are never left cut off: the model gets all the room the context has left, and if it
    still runs out, it is asked to carry on from where it stopped (thinking off, so the room goes to
    the answer) and the parts are joined. If it thinks past THINK_BUDGET (or spends all its room
    thinking) before writing anything, it is stopped and answers again with thinking off; if that
    still comes back empty it is asked once more to answer directly."""
    from . import llm

    think = llm._think_value()
    base = dict(model=model_name(), stream=True, keep_alive="15m")
    opts = lambda msgs: {"temperature": 0.3, "num_ctx": llm.context_size(),  # noqa: E731
                         "num_predict": _answer_room(msgs)}
    try:
        kwargs = {**base, "messages": messages, "options": opts(messages)}
        if think is not None:
            kwargs["think"] = think
        result: dict = {}
        budget = min(THINK_BUDGET, _answer_room(messages) // 2) if think is not False else None
        async for ev in _stream_once(kwargs, result, budget):
            yield ev
        answer = result.get("text", "")
        direct = messages[:-1] + [{**messages[-1], "content": messages[-1]["content"]
                                   + "\n\n(Answer directly now: no long deliberation, just the explanation.)"}]
        for attempt in (messages, direct):  # no answer yet: ask again, thinking off
            if answer.strip():
                break
            result = {}
            retry = {**base, "messages": attempt, "options": opts(attempt)}
            if think is not None:
                retry["think"] = False
            async for ev in _stream_once(retry, result, THINK_BUDGET):
                yield ev
            answer = result.get("text", "")
        if not answer.strip():
            yield {"type": "error", "message": "The model sent back an empty answer three times. Check that Ollama is "
                                               f"running and that '{model_name()}' works (ollama run "
                                               f"{model_name()}), then ask again."}
            return
        for _ in range(MAX_CONTINUES):
            if not result.get("cut_off") or not answer.strip():
                break
            more = messages + [{"role": "assistant", "content": answer},
                               {"role": "user", "content": "You were cut off. Continue your answer exactly where it "
                                                           "stopped – don't repeat anything or start over."}]
            result = {}
            cont = {**base, "messages": more, "options": opts(more)}
            if think is not None:
                cont["think"] = False
            async for ev in _stream_once(cont, result):
                yield ev
            answer += result.get("text", "")
        if result.get("cut_off"):
            yield {"type": "text", "text": "\n\n_(This answer is very long and was stopped. Ask about one part of it "
                                           "for the rest.)_"}
        yield {"type": "done"}
    except asyncio.TimeoutError:
        yield {"type": "error", "message": f"Ollama didn't answer within {settings.ollama_timeout:.0f} seconds. "
                                            "If a full scan is running it may be busy – try again after it finishes."}
    except Exception as exc:  # connection refused, model missing, ...
        log.warning("chat failed: %s", exc)
        text = str(exc)
        if "connect" in text.lower() or "refused" in text.lower():
            text = f"Can't reach Ollama at {settings.ollama_host}. Make sure the Ollama app is running."
        elif "not found" in text.lower():
            text = f"Ollama model '{model_name()}' isn't installed. Run: ollama pull {model_name()}"
        yield {"type": "error", "message": text}
