# SPY Options Desk

A pre-market decision-support dashboard for trading **SPY options only**. Each morning an AI
research agent (Claude with web search) scans the catalysts that move the market, scores each
category from **-100 (extremely bearish) to +100 (extremely bullish)**, writes a daily briefing,
and combines everything with a technical read of SPY into one **overall day score**.

> Decision support only — not financial advice. Options can lose 100% of the premium paid.

## What's on screen

**Dashboard**
- **Overall day score** (-100..+100) with a big BULLISH / BEARISH / NEUTRAL DAY verdict and gauge.
- **News composite** and **SPY technicals** scores, and an **alignment check** that tells you
  whether the chart confirms the news or diverges from it.
- **SPY options posture**: directional bias, confidence, a plain-language strategy idea, the
  VIX-implied expected move for the day and week, and cautions (e.g. CPI at 8:30 today).
- **AI daily summary**: briefing, key takeaways, what to watch today, upside/downside risks.
- **Catalyst categories**, each scored with confidence, headline, rationale and sources (click a card).
- Today's events, upcoming high-impact events, and a score history chart.

**SPY Analysis** — price chart with SMA 20/50/200, technical score breakdown, signals
(support breaks, breakouts, MA crosses, VIX spikes), key levels and indicators.

**Calendar** — month view and list of market-moving dates: CPI/PPI/PCE, jobs, FOMC, mega-cap
earnings, OPEX and quad witching, market holidays and early closes.

## How the scores work

| Score | Source |
|---|---|
| Category scores | Claude researches each category online, then scores it against a fixed rubric. ±50 and beyond is reserved for news that moves the whole index (hot CPI, war, mega-cap blowout earnings); quiet or priced-in news stays near 0. Each score has a 0–1 confidence. |
| News composite | 70% confidence-weighted average of the categories + 30% the single most extreme category, so one major shock isn't averaged away by quiet categories. Base weights are in `backend/categories.py`. |
| SPY technicals | Computed in code from daily data: trend (price vs SMA 20/50/200, golden/death cross) 30%, momentum (RSI, MACD) 20%, short-term (EMA 9/21, 5-day return) 15%, support/resistance (swing levels, breaks, prior-day range, 52-week extremes) 20%, volatility (VIX level and change) 15%. |
| Overall day score | News 55% / technicals 45% (set in `.env`). When news and chart point opposite ways, the score is pulled 25% toward zero and flagged as a divergence. |

Labels: ≥ 60 Strong Bullish · 20 to 59 Bullish · -19 to 19 Neutral · -59 to -20 Bearish · ≤ -60 Strong Bearish.

### Catalyst categories scanned
Global & geopolitical · Federal Reserve & rates · Inflation (CPI/PPI/PCE) · Economic data & labor ·
Mega-cap earnings & guidance · Big-name corporate & sector news · Fiscal policy & government ·
Market sentiment & positioning. Add or reweight categories in `backend/categories.py`.

## Setup

Requires Python 3.11+.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
ant auth login   # or set ANTHROPIC_API_KEY in .env
uvicorn backend.main:app --reload
```

Open http://localhost:8000, click **Run morning scan**, then **Calendar → Refresh with AI agent**
once a week or so.

- **Try it without an API key:** set `DEMO_MODE=1` in `.env` to explore the UI with sample data.
- **Automatic morning scan:** with `AUTO_SCAN_TIME=08:45` the calendar and news scan run each
  trading day at 8:45 AM ET while the server is running.
- Market data comes from Yahoo Finance (`yfinance`) and refreshes every 5 minutes. If the download
  fails the app shows sample data and a red warning banner.
- If Claude Code warns that its own `/login` is expiring, run `/login` before using `ant auth login`.

### Cost
A morning scan makes 8 research calls with web search plus 1 scoring call on Claude Opus 5.5
(`CLAUDE_MODEL` in `.env`). The calendar refresh is 2 calls. Server-side refusal fallback is
enabled, so if a request is declined it is retried on a fallback model automatically.

## Project layout

```
backend/
  main.py             FastAPI app, scan job, auto-scan scheduler, API routes
  news_agent.py       research each category (parallel) -> score + write the brief
  claude_client.py    Anthropic SDK calls: web research and structured (validated JSON) output
  calendar_service.py AI calendar agent + merge with computed dates
  market_calendar.py  NYSE holidays, early closes, OPEX/quad witching, FOMC dates
  technicals.py       SPY indicators, support/resistance, technical score
  scoring.py          news composite, overall score, alignment, options posture
  market_data.py      yfinance download + cache + demo series
  categories.py       catalyst categories and weights
frontend/             dashboard (plain HTML/CSS/JS, no build step)
tests/                pytest suite (no network needed)
data/                 cached briefs, calendar and score history (JSON)
```

Run the tests with `pytest`.

## API
`GET /api/dashboard` · `POST /api/scan` · `GET /api/scan` · `GET /api/spy` ·
`GET /api/calendar?days=60` · `POST /api/calendar/refresh` · `GET /api/history`
