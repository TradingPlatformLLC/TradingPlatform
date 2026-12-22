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
- **AI daily summary**: briefing, key takeaways, what to watch today, upside/downside risks. The AI
  sees all three charts (1 Day, 1 Week, 120 Sessions) with their scores, levels and signals, plus the
  learned chart mix and what you trade, so it judges whether the chart confirms the news the same way
  the day score does and calls out when the charts disagree with each other.
- **Time period toggle** (Learned mix · 1 Day · 1 Week · 120 Sessions) at the top: switches which
  technical score the SPY technicals tile, the overall day score, the alignment check and the options
  posture use. The news score is the same in all of them. **Learned mix** is the default and the
  version Score History saves and grades: a blend of all three charts' technical scores whose weights
  the program learns (see "The chart mix" below). The other choices show one chart alone (120 Sessions
  with learned weights, 1 Day and 1 Week with plain weights). The score card says what it is about:
  "day" on 1 Day, "week" on 1 Week, "120-session trend" on 120 Sessions, and on the learned mix "day"
  (or "week" if you trade weeklies). The choice is remembered.
- **Catalyst categories**, each scored with confidence, headline, rationale and sources (click a card).
- Today's events, upcoming high-impact events, and a score history chart.

**SPY Analysis** — candlestick chart (green up, red down) you can switch between **1 Day** (5-minute candles, pre-market/after-hours shaded), **1 Week** (last 5 sessions, 15-minute) and **120 Sessions** (daily). It shows support & resistance, session high/low, prior-day high/low and previous close, and the chart's own gear turns indicators on and off: SMA 20/50/200, EMA 9/21, Bollinger Bands, VWAP, volume, pre-market high/low, or a line chart instead of candles. Also: technical score breakdown, signals
(support breaks, breakouts, MA crosses, VIX spikes), key levels and indicators.

The **technical score breakdown follows the chart you're looking at**: on **1 Day** it scores the
5-minute bars, on **1 Week** the 15-minute bars (a month of them, so the 200-bar average has enough
history), and on **120 Sessions** the daily bars. The chips above the score show all three at once;
click one to switch. The signals, key levels and indicators below follow the chart too. On the
intraday charts the averages, RSI and MACD are per bar, the short-term move is the last hour (1 Day)
or day (1 Week) compared with a normal move of that length, and the prior range and highs/lows are
the prior day and session (1 Day) or prior week and 5 days (1 Week). The overall day score uses
the learned mix of all three (below). Every saved prediction keeps all three
breakdowns: Score History shows them side by side ("Chart scores 1D · 1W · 120") and the
prediction pop-up has a tab for each.

Each technical part has a **How it got …** link that lists every rule that added or took away points
(e.g. "Price is below the EMA9: -30 pts"), so you can see exactly where a score like -100 comes from.

**Ask AI** — the blue **Ask AI** button in the bottom-right corner opens a chat with your local
Ollama model. Ask it why something scored the way it did ("Why is Short-term at -100?", "Why did you
score geopolitics -35?", "Why was Tuesday's prediction wrong?"). The **Ask AI why** buttons on each
SPY chart part, each news category pop-up, the overall day score and each Score History prediction
ask that question for you. With every question the model is sent everything the app is showing:
the news scores with its own reasoning from the scan, the exact rule-by-rule points behind each
chart part, the indicator values and levels, the learned weights and recent graded predictions, so
it explains the real numbers rather than guessing. Answers appear as they're written; **Stop** cuts
one short, **New chat** starts over, and the conversation is kept if you refresh the page. If a full
scan is running, answers wait until Ollama is free. Turning AI thinking off in Settings makes
answers come back faster. Answers always finish: one that runs out of room is continued where it
stopped, and if the model keeps thinking (about 3,000 tokens) without starting the answer, it is
stopped and asked again with thinking off, so you get an answer instead of a long silent wait.

**Volatility & expected move** (dashboard card) — direction is only half of an options trade; this
card answers "are options cheap or expensive, and how far is SPY priced to move?":
- **VIX vs realized volatility:** VIX (implied) against how much SPY actually moved over the last 20
  and 10 days, annualized the same way. VIX normally sits about 2–4 points higher. 4+ points higher =
  **options rich** (selling premium, e.g. credit spreads or iron condors, has the statistical edge);
  at or below realized = **options cheap** (debit spreads and long options are better value).
- **Term structure:** VIX9D · VIX · VIX3M. Normally rising (contango, calm). VIX above VIX3M
  (**inverted**) means stress now: moves run bigger; avoid undefined-risk short premium. VIX9D above
  VIX usually means a scheduled event in the next week. Also VIX's place in its 1-year range and VVIX.
- **Market's expected move:** the at-the-money SPY straddle (call + put) for the expiry that matches
  **What I trade** (0DTE today's, 1–2 DTE the next one, weekly about 5 trading days out), with the
  price range it implies, compared with the VIX-based estimate for the same time left. A straddle 20%+
  above the VIX estimate means something specific (CPI, FOMC, earnings) is priced into that expiry.
  Before the open the option prices are the last session's trades; they refresh after the open.
The options posture card adds a volatility note, the daily AI summary and Ask AI use all of it, and
each saved prediction keeps the regime and straddle from scan time for later review. None of it
changes the day score. Data: Yahoo Finance (^VIX9D, ^VIX3M, ^VVIX and the SPY option chain).

**Calendar** — month view and list of market-moving dates: CPI/PPI/PCE, jobs, FOMC, mega-cap
earnings, OPEX and quad witching, market holidays and early closes.
Once an event has happened, every **full scan** fills in its **actual result**: e.g. Retail Sales
m/m "Actual 0.6% · forecast 0.3% · previous 0.1% – above forecast", or an earnings report's EPS
against the estimate. Economic numbers come from the calendar feed when it has them; otherwise the
AI reads the headlines published since the release and takes the number only if a headline states
it (if not, the next full scan tries again, for up to a week). The app then checks that number
against the headlines itself: it's only saved if a headline really contains it, and the sign comes
from the headline (a small model sometimes garbles or drops a minus sign). Earnings results come from Yahoo
Finance, and the last two weeks' earnings stay on the calendar. Results show in the calendar, the
event pop-up, today's events on the dashboard, the daily AI summary and Ask AI.
Fed officials' scheduled speeches are listed too (as low impact). Under the month, the Calendar page
says how current it is: "Economic releases known through Sat Dec 19" and when the earnings dates
were last checked, or an **Out of date** warning when this week's releases haven't been fetched or
the earnings dates are more than 3 days old. The free feed only lists the current week, so next
week's releases appear on Sunday. The calendar is refreshed at the start of every full scan, by
the first quick update of each day, and hourly by the quick update while it's out of date.

## Where the data comes from

| Data | Source (all free, no keys) |
|---|---|
| SPY and VIX prices | Yahoo Finance via `yfinance`: daily bars, with today kept current from 1-minute bars (pre-market and after-hours included). Refreshed every 5 minutes and on every quick update |
| News headlines | Google News RSS searches (queries per category in `backend/categories.py`) and Yahoo Finance news for SPY, the index, VIX, oil, the 10-year yield and the mega-caps |
| Mega-cap earnings dates | Yahoo Finance via `yfinance` |
| This week's US economic releases, with forecast and previous values, and Fed officials' speeches | the free Forex Factory weekly calendar feed (unofficial; it only covers the current week, so past weeks are kept) |
| Holidays, early closes, OPEX, quad witching, 2026 FOMC dates | computed in `backend/market_calendar.py` |

A local model can't browse the web, so the app gathers the headlines itself (up to 25 from the last
72 hours per category) and gives them to the model. The model is told to use only those headlines.

**Score History** — the system tracks itself and learns. See below.

## How it learns from its own track record

1. **Track:** the first full scan of each trading day is saved as that day's prediction (whether you
   clicked **Run full scan** or it ran on its own at start-up or on the schedule), with every
   category score, the technical score and its breakdown, and the overall score. Later scans that day
   and quick updates refresh the screen but don't change the saved prediction, so the history grades
   what you saw when you planned the day. A prediction is only ever saved for **today**, and only
   while the market is open for it: in **pre-market** (from 4:00 AM New York time) or during the
   **trading session**, up to the close (4:00 PM, or 1:00 PM on the half days: July 3, the day after
   Thanksgiving and Christmas Eve). A scan overnight, in the evening, at the weekend or on a market
   holiday updates the screen but saves nothing; the scan bar says so.
   To remove a day, open it in Score History and click **Delete this prediction**; if it was already
   graded, the learned weights are rebuilt as if that day never happened.
2. **Grade:** the day's **final grade** runs on its own at the time chosen in the gear menu
   (**Final grade**: 15 minutes to 4 hours after the close, default 4:15 PM ET; on 1:00 PM half days
   it counts from 1:00 PM). If the program isn't running then, it grades as soon as it starts. A
   **full scan after the close** also does the final grade first, whatever time Settings says (but not
   before 15 minutes after the close, when Yahoo has the official close; a scan before then says when
   it will run), so you can close the program right after it. The
   prediction is compared with SPY's actual move for the way you
   trade (gear → **What I trade**):
   - **0DTE** – from that day's open to its close (an overnight gap doesn't count);
   - **1–2 DTE** (the default) – from the previous close to that day's close;
   - **Weekly (3–7 DTE)** – from the previous close to the close 5 trading days later, so the grade
     arrives a week later, using a 5-day expected move.

   Each prediction remembers the setting it was made with, so changing it only affects new ones. The move is measured against the move the VIX expected, so a 1% drop on
   a calm day counts for more than on a wild day: one expected move = 40 points, 2.5 = 100.
3. **Learn:** each category has a separate **bearish** and **bullish** multiplier. If war news
   scored -60 and SPY fell much harder than predicted, the geopolitics bearish multiplier goes up,
   so similar news scores more bearish next time. If bullish news was followed by a weaker move
   than predicted, its bullish multiplier goes down. The news-versus-chart blend also shifts toward
   whichever side pointed the right way. Each day's change is small and capped (multipliers stay
   between ×0.3 and ×3), and multipliers drift slowly back toward ×1 without new evidence, so one
   odd day can't wreck the model.
4. **Chart parts learn too:** each prediction also saves the SPY technical breakdown (trend,
   momentum, short-term, support/resistance, volatility/VIX) plus key indicator values (RSI, MACD,
   moving averages, ATR, VIX). Each chart part gets its own bearish and bullish multiplier, learned
   the same way as the news categories, so if momentum readings keep calling the day right they
   count for more. Days scanned before this update have no breakdown saved, so chart-part learning
   starts with new predictions.
5. **The chart mix:** the technical part of the day score blends the 1 Day, 1 Week and 120 Sessions
   technical scores. Each trading style starts from its own mix (1 Day / 1 Week / 120 Sessions):
   0DTE 50/20/30, 1–2 DTE 40/30/30, weekly 20/50/30. After each graded prediction, weight moves
   toward the charts that pointed the right way (each chart keeps between 5% and 90%). Each style
   learns its own mix from the predictions graded its way. Score History's learned-weights card
   shows all three mixes and marks the one in use.

**The day's close forecast (the real prediction):** the first full scan of each trading day also
predicts where SPY **closes that day**: direction (up, down, or flat = under half an expected move),
the % change from yesterday's close, the closing price, a likely closing range, the chance of
closing up, the main drivers and what would make it wrong. It blends two forecasts:
- **AI forecast:** one AI call that reads everything – every news category with its reasoning, the
  1 Day, 1 Week and 120 Sessions charts, the learned day score, SPY's move so far (overnight and
  pre-market), the volatility regime and the options market's expected move, today's events and any
  results already out, which inputs have proven predictive, and its own track record (e.g. "your
  forecasts have been too bullish by 0.2%").
- **Formula forecast:** the learned day score turned into a move on the grading scale (40 points =
  one VIX-expected daily move).

The blend starts at 60% AI and is learned: after each graded day it moves toward whichever forecast
was closer. The dashboard shows today's saved forecast under the day score; Score History adds a
**Close forecast** column (✓/✗ at the close), a **Close forecast accuracy** card (direction right
compared with "always up", average miss in % and in expected moves, how often the close landed in the
range, AI against formula) and the full forecast in each day's pop-up. Later scans that day don't
change it: each makes a **new prediction** from the latest news, charts and price, shown just below the
original on the dashboard and sent to your phone. It's replaced by the next scan and never saved in Score
History, graded or learned from. The day score is still saved, graded and learned from as before.

**Prediction or reaction?** Each prediction records when it was made: **before the open** (a true
forecast) or **after the open** (tagged "after open" in the table). Whatever SPY had already moved by
the time of the scan (the overnight gap seen in the pre-market price, or the morning for a late
scan) was a reaction, not a prediction, so the learning judges each prediction on SPY's move **after
the scan**. The pop-up shows both. The scan also keeps when each headline was published, and quick
updates log headlines that came out after the scan ("News after the scan": before the open or during
the session), news the prediction couldn't have known. Keep quick updates on during the day for this.

**Surprise news (a war announced at noon):** the morning prediction is never changed: it is the
record of what was knowable at the scan, and the day still counts as a right or wrong call. But at
the final grade the app does one last headline check, then one AI call scores only the headlines
that came out after the scan, with the same rubric as the full scan (e.g. Geopolitics −85). Before
learning, the part of the move that late news explains is taken out: if SPY fell to −100 and the
late news scored −80, the model learns from −20, so the morning inputs aren't punished for news they
couldn't see. It only ever shrinks the miss (it counts only when the late news points the way SPY
moved past the prediction, never more than the miss, and not at all under 20 points). Days where it
explains 20+ points are tagged **surprise day**, shown apart above the inputs table, and left out of
the per-input report so one shock doesn't make an input look misleading. The same line shows how
often SPY went the way the late news pointed. If the AI can't score the late news, the day is graded
on the full move as before; a day with late headlines waits for this check (up to a day) before it
is graded.

**Which inputs actually predict SPY:** every news category, the news score, the technical score, each
chart (1 Day, 1 Week, 120 Sessions) and each chart part is graded on its own. An input that scored at
least 20 from zero "made a call", which is right if SPY then moved that way after the scan. The card
shows each input's calls, how many were right, its correlation with the move (−1 to +1), the weight
the learning has given it, and a verdict: **predictive** (10+ calls, 55%+ right), **misleading** (45%
or less), **no clear edge**, or **too few days**. It also compares predictions made before and after
the open. Each prediction's pop-up has "How each input did" for that day. The learning already uses
this: an input whose scores don't line up with what SPY does gets its multiplier lowered over time,
and one that keeps calling it right counts for more.

**What Actual, Error and Call mean:** Actual is SPY's move over the prediction's grading window
(see "What I trade" above; for 1–2 DTE, from the previous close to that day's 4:00 PM close), in
VIX-expected moves (one expected move = 40 points). Error is
Actual minus the predicted overall day score. Call is right if SPY closed the way a bullish or
bearish prediction said, or, for a Neutral prediction (-19..+19), if the day stayed quiet (Actual
also within -19..+19).

**Each chart's score is graded too.** The card "How well each chart's technical score reads the
market" grades the 1 Day and 120 Sessions technical scores against that day's close, and the
1 Week score against SPY's move over the next 5 trading days (its grade arrives a week later,
using a 5-day expected move). It shows each chart's hit rate and average error, and the
best-performing chart is outlined in green. In the prediction table the chart scores get a small
✓ or ✗, and each chart tab in a prediction's pop-up says what it was graded against. These grades
are for comparison; the prediction and the learning use the overall day score.

While a day is **waiting for the close**, Score History shows where it stands right now (marked
"so far" / "not final"): SPY's move since the previous close, the actual score and error it would
get, whether the call is on track, and exactly which weights the model would change, if SPY closed
at the latest price. It updates with every quick update. Nothing is saved until the final grade
(Settings → Final grade, default 4:15 PM ET), which uses the official close.

The **Score History** tab shows prediction against reality, accuracy (overall, last 20 days, and
first half versus second half), the current learned weights (news categories and SPY chart parts), a log of every adjustment with the
reason, and every prediction (click one for its details). **Reset learning** puts the weights back
to the defaults but keeps the history.

Be patient with it: daily moves are noisy, so the learning needs weeks of scans to separate real
patterns from luck, and months for rare events like war news. Days are only graded against real
SPY data, never sample data. Scanning before the open gives the cleanest grading.

## How the scores work

| Score | Source |
|---|---|
| Category scores | The local model reads each category's headlines (one category per call) and scores it against a fixed rubric. ±50 and beyond is reserved for news that moves the whole index (hot CPI, war, mega-cap blowout earnings); quiet or priced-in news stays near 0. Each score has a 0–1 confidence. |
| News composite | 70% confidence-weighted average of the categories + 30% the single most extreme category, so one major shock isn't averaged away by quiet categories. Categories marked **Quiet** (below) are left out. Base weights are in `backend/categories.py`. |
| SPY technicals | Computed in code from daily data: trend (price vs SMA 20/50/200, golden/death cross) 30%, momentum (RSI, MACD) 20%, short-term (EMA 9/21, 5-day return) 15%, support/resistance (swing levels, breaks, prior-day range, 52-week extremes) 20%, volatility (VIX level and change) 15%. |
| Overall day score | News 55% / technicals 45% (set in `.env`). When news and chart point opposite ways, the score is pulled 25% toward zero and flagged as a divergence. |

Labels: ≥ 60 Strong Bullish · 20 to 59 Bullish · -19 to 19 Neutral · -59 to -20 Bearish · ≤ -60 Strong Bearish.

### Catalyst categories scanned
Global & geopolitical · Federal Reserve & rates · Inflation (CPI/PPI/PCE) · Economic data & labor ·
Mega-cap earnings & guidance · Big-name corporate & sector news · Fiscal policy & government ·
Market sentiment & positioning. Add or reweight categories in `backend/categories.py`.

### Scheduled releases: release days and off days
Many catalysts are known in advance: CPI, PPI, PCE, the jobs report, retail sales, FOMC decisions
and mega-cap earnings dates. Wars, sanctions and policy surprises are not. So each full scan first
refreshes the calendar, then treats the four categories with scheduled releases (Fed & rates,
Inflation, Economic data, Mega-cap earnings) by what's on it (`backend/catalyst_schedule.py`):

| Tag on the card | When | How it's scored |
|---|---|---|
| **Release day** | a release in that category today, or late yesterday (an FOMC decision at 2 PM, earnings after the close) | around the release: before it's out, on what's priced in (low confidence); after it, on the surprise against the forecast |
| **Off day** | nothing scheduled | only headlines from the last 18 hours, and only genuinely new developments (an unscheduled Fed statement, a profit warning); previews and rehashes score 0 |
| **Quiet** | nothing scheduled, and nothing new (no fresh headlines, which skips the AI call, or an off-day score under 20) | shown as quiet, left out of the news score and not learned from |
| **Calendar not current** | this week's releases couldn't be fetched or the earnings dates are stale | scored the usual way, so a release day is never mistaken for a quiet one |

Geopolitics, fiscal policy, corporate news and sentiment have no schedule and are scored on every
scan. In Score History, "Which inputs predict SPY" shows each scheduled category's hit rate on its
release days and how many quiet days it had.

## Setup

Requires Python 3.11+ and [Ollama](https://ollama.com).

**Windows, the easy way:** double-click **`start.bat`**. The first time, it sets up Python
packages, creates `.env` and downloads the AI model, which takes several minutes. After that it
starts Ollama if needed, starts the app and opens http://localhost:8000 in your browser. Keep its
window open while you use the app; close it to stop the app.

**Updating:** download the new ZIP, extract it over the folder (replace the files) and run
`start.bat`. If an older copy of the app is still running in the background, `start.bat` notices
(it compares the running app's version with the `VERSION` file) and restarts it, so the update is
really used. The running version is shown at the top of **Settings**.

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
3. Open http://localhost:8000. A full scan starts by itself when the program starts (see below);
   you can run another any time with **Run full scan**. While a scan runs (started by you, at
   start-up or on the schedule) the button turns red and reads **Stop scan**: click it to stop the
   scan and its AI calls. Nothing from a stopped scan is saved, and the dashboard keeps the previous
   scan. In its last second or two, while it saves, a scan can no longer be stopped.

- **Choosing a model:** the default is `qwen3.5:9b`, which fits a 12 GB graphics card. Set
  `OLLAMA_MODEL` in `.env` to use any other model you've pulled with `ollama pull`: `qwen3.5:4b`
  for machines without a strong GPU, or a larger model if your hardware can run it. After a scan,
  `ollama ps` should show `100% GPU`; if part of the model is on the CPU, it's too big.
- **Thinking mode:** `OLLAMA_THINK=on` (the default) lets the model reason before it scores, which
  is slower but more careful. Set it to `off` for faster scans, or `auto` to use the model's own
  default.
- **Speed:** a scan is 9 model calls (one per category plus the summary). On a laptop this can
  take a few minutes; a GPU makes it much faster. While the headlines download, the model is
  loaded into the graphics card, and the calendar and SPY charts are fetched at the same time as
  the news is scored (Yahoo Finance downloads still go one at a time, because the download library
isn't safe to run in parallel; if the 1-minute data comes back empty the scan tries once more, and if
a 1 Day or 1 Week score still can't be saved, Score History shows why when you point at the "–",
and the next full scan that day fills in just that score, leaving the rest of the prediction as it
was; one filled in after the open is marked * and shown, but not graded or learned from).
When a scan finishes, the bar under the header shows where the time went
  (news download, AI scoring, AI summary, model loading) and the AI's writing speed. On a recent
  12 GB card a 9B model writes roughly 40+ tokens (word pieces) a second; far below that usually means part of the model
  is running on the CPU (check `ollama ps`). If you have spare GPU memory, raise `OLLAMA_CONCURRENCY`.
- **No stuck scans, no wasted thinking:** every AI call uses the same 16,384-token context (or
  `OLLAMA_NUM_CTX` if larger), so the model never reloads between a scan and Ask AI, and gets all
  the room left after its prompt for thinking and the answer. A scan call still thinking past
  `OLLAMA_THINK_BUDGET` tokens (default 3,000) is stopped and answers at once from its own reasoning
  so far, with thinking off. A call that takes longer than `OLLAMA_TIMEOUT` seconds is retried with
  thinking off, so a model that keeps reasoning can't stall the scan. When a scan ends, the bar
  under the header turns green ("Scan finished") or red ("Scan failed").
- **Try it without Ollama:** set `DEMO_MODE=1` in `.env` to explore the UI with sample data.
- **Settings (gear icon, top right):**
  - **Time zone and clock:** pick your time zone (Central by default) and a 12- or 24-hour clock.
    Every time in the app follows it: events, charts, scan times, even "8:30 AM ET" written in
    the AI briefing.
  - **Scans:** turn the start-up scan and the scheduled scan on or off, set the scheduled scan time
    in your own time zone, and choose how often quick updates run.
  - **AI:** turn AI thinking mode on or off.
  - Changes save instantly to `data/user_settings.json` and are kept every time you open the app.
    The values in `.env` are only the starting defaults.
- **Full scan vs. quick update:**
  - The **full scan** has the AI read and score every news category and write a new briefing, which
    takes a few minutes. It runs when the program starts (`SCAN_ON_START=1`; skipped if one ran in
    the last hour), at `AUTO_SCAN_TIME` on trading days, and whenever you click
    **Run full scan**.
  - The **quick update** uses no AI and takes seconds. Every `QUICK_UPDATE_MINUTES` (default 15) it
    refreshes SPY data, the calendar and grading, and checks the news feeds for headlines published
    since the last full scan. Click **Quick update** to run one now. New headlines appear in the
    "New since the last full scan" card and as "+N new" badges on the categories. They aren't
    scored until the next full scan.
  - Each quick update also recalculates the **technical score breakdown** (and so the overall day
    score) from the fresh prices. Before the open it uses the pre-market price as today's bar. The
    SPY Analysis page says when the breakdown was last updated and what Score History saved for the
    day; quick updates never change Score History.
  - The SPY numbers on the dashboard also refresh every 5 minutes on their own.
- **Scheduled full scan** (Settings → Scans): runs each trading day at the time you choose while
  the program is running, unless a full scan already ran in the last hour. **Repeat the full scan**
  runs it again every 30 minutes to 4 hours after that, until the close (1:00 PM on half days);
  a scan you start yourself counts, so the next one is measured from it. Each scan takes a few
  minutes and keeps the graphics card busy, and Score History keeps the day's first scan. Settings
  shows when the next scheduled scan will start. (`AUTO_SCAN_TIME=08:45` in `.env` sets the
  starting default.)
- **Phone notifications** (Settings → Phone notifications), free through the **ntfy** app (App
  Store / Google Play, no account). ntfy doesn't use phone numbers: your phone subscribes to a
  private *topic name*. Press **Make one up** (or type your own, 6–64 letters, numbers, - or _),
  subscribe to the same name in the ntfy app (tap **+**), then press **Send test**. After a full
  scan you get the date and time, SPY's current price, the expected range by the close of your
  expiry (from the options market; 0DTE today's, 1-2 DTE the next day's, weekly about 5 trading days
  out), the day score with its news and chart parts, today's close forecast, the options posture
  and today's events in your time zone. **When to send:** after the morning scan
  (the day's first, the one Score History saves), also after later scans when the day score moves
  20+ points or changes label, or after every full scan. Anyone who knows the topic name can read
  it, so keep it private. A failed notification never affects the scan; Settings shows the last
  one sent or the error. `NTFY_SERVER` in `.env` points it at your own ntfy server if you run one.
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
  chat.py             "Ask AI" chat: snapshot of every score and rule, streamed Ollama answers
  calendar_service.py earnings dates + weekly economic releases, merged with computed dates; how current it is
  notify.py          phone notifications through ntfy (the message and when to send it)
  catalyst_schedule.py  which news categories have a scheduled release today (release day / off day / quiet)
  market_calendar.py  NYSE holidays, early closes, OPEX/quad witching, FOMC dates
  technicals.py       SPY indicators, support/resistance, technical score
  scoring.py          news composite, overall score, alignment, options posture
  learning.py         prediction tracking, grading against SPY's close, weight learning
  market_data.py      yfinance download + cache + demo series
  categories.py       catalyst categories and weights
frontend/             dashboard (plain HTML/CSS/JS, no build step)
tests/                pytest suite (no network needed)
data/                 cached briefs, calendar and score history (JSON)
```

Run the tests with `pytest`.

## API
`GET /api/dashboard` · `POST /api/scan` · `GET /api/scan` · `GET /api/spy` ·
`GET /api/calendar?days=60` · `POST /api/calendar/refresh` · `GET /api/history` ·
`POST /api/chat` (streams the answer as newline-separated JSON)
