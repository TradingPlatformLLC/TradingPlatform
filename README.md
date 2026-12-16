# SPY Options Desk

A pre-market decision-support dashboard for trading **SPY options only**. Each morning it collects
the news for every catalyst that moves the market, has a **local AI model running in Ollama** score
each category from **-100 (extremely bearish) to +100 (extremely bullish)** and write a daily
briefing, and combines everything with a technical read of SPY into one **overall day score**.

No API keys and no paid services: market data and news come from free sources, and the AI runs on
your own computer.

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

## Where the data comes from

| Data | Source (all free, no keys) |
|---|---|
| SPY and VIX prices | Yahoo Finance via `yfinance`, refreshed every 5 minutes |
| News headlines | Google News RSS searches (queries per category in `backend/categories.py`) and Yahoo Finance news for SPY, the index, VIX, oil, the 10-year yield and the mega-caps |
| Mega-cap earnings dates | Yahoo Finance via `yfinance` |
| This week's US economic releases, with forecast and previous values | the free Forex Factory weekly calendar feed (unofficial; it only covers the current week, so past weeks are kept) |
| Holidays, early closes, OPEX, quad witching, 2026 FOMC dates | computed in `backend/market_calendar.py` |

A local model can't browse the web, so the app gathers the headlines itself (up to 25 from the last
72 hours per category) and gives them to the model. The model is told to use only those headlines.

## How the scores work

| Score | Source |
|---|---|
| Category scores | The local model reads each category's headlines (one category per call) and scores it against a fixed rubric. ±50 and beyond is reserved for news that moves the whole index (hot CPI, war, mega-cap blowout earnings); quiet or priced-in news stays near 0. Each score has a 0–1 confidence. |
| News composite | 70% confidence-weighted average of the categories + 30% the single most extreme category, so one major shock isn't averaged away by quiet categories. Base weights are in `backend/categories.py`. |
| SPY technicals | Computed in code from daily data: trend (price vs SMA 20/50/200, golden/death cross) 30%, momentum (RSI, MACD) 20%, short-term (EMA 9/21, 5-day return) 15%, support/resistance (swing levels, breaks, prior-day range, 52-week extremes) 20%, volatility (VIX level and change) 15%. |
| Overall day score | News 55% / technicals 45% (set in `.env`). When news and chart point opposite ways, the score is pulled 25% toward zero and flagged as a divergence. |

Labels: ≥ 60 Strong Bullish · 20 to 59 Bullish · -19 to 19 Neutral · -59 to -20 Bearish · ≤ -60 Strong Bearish.

### Catalyst categories scanned
Global & geopolitical · Federal Reserve & rates · Inflation (CPI/PPI/PCE) · Economic data & labor ·
Mega-cap earnings & guidance · Big-name corporate & sector news · Fiscal policy & government ·
Market sentiment & positioning. Add or reweight categories in `backend/categories.py`.

## Setup

Requires Python 3.11+ and [Ollama](https://ollama.com).

**Windows, the easy way:** double-click **`start.bat`**. The first time, it sets up Python
packages, creates `.env` and downloads the AI model, which takes several minutes. After that it
starts Ollama if needed, starts the app and opens http://localhost:8000 in your browser. Keep its
window open while you use the app; close it to stop the app.

**Manual setup (any system):**

1. Install Ollama and download a model (about 5 GB):
   ```bash
   ollama pull qwen3.5:9b
   ```
2. Install and start the app:
   ```bash
   python -m venv .venv
   source .venv/bin/activate          # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   cp .env.example .env               # Windows: copy .env.example .env
   uvicorn backend.main:app --reload
   ```
3. Open http://localhost:8000 and click **Run morning scan**. The first scan of the day also
   refreshes the calendar.

- **Choosing a model:** the default is `qwen3.5:9b`, which fits a 12 GB graphics card. Set
  `OLLAMA_MODEL` in `.env` to use any other model you've pulled with `ollama pull`: `qwen3.5:4b`
  for machines without a strong GPU, or a larger model if your hardware can run it. After a scan,
  `ollama ps` should show `100% GPU`; if part of the model is on the CPU, it's too big.
- **Thinking mode:** `OLLAMA_THINK=on` (the default) lets the model reason before it scores, which
  is slower but more careful. Set it to `off` for faster scans, or `auto` to use the model's own
  default.
- **Speed:** a scan is 9 model calls (one per category plus the summary). On a laptop this can
  take a few minutes; a GPU makes it much faster. If you have spare GPU memory, raise
  `OLLAMA_CONCURRENCY`.
- **Try it without Ollama:** set `DEMO_MODE=1` in `.env` to explore the UI with sample data.
- **Automatic morning scan:** with `AUTO_SCAN_TIME=08:45` the scan runs each trading day at
  8:45 AM ET while the server is running.
- If Ollama isn't running or the model isn't downloaded, the scan stops right away and the
  dashboard tells you what to do. If the SPY price download fails, the app shows sample data and a
  red warning banner.

## Project layout

```
backend/
  main.py             FastAPI app, scan job, auto-scan scheduler, API routes
  news_agent.py       collect news per category -> score each with Ollama -> write the brief
  news_sources.py     Google News RSS + Yahoo Finance news collection
  llm.py              Ollama calls with JSON output validated against Pydantic models
  calendar_service.py earnings dates + weekly economic releases, merged with computed dates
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
