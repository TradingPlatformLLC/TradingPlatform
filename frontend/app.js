"use strict";

const $ = (id) => document.getElementById(id);
// Links come from news feeds: only ordinary web addresses are ever made clickable.
const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? esc(u) : "#");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n, d = 1) => (n === null || n === undefined || Number.isNaN(n) ? "–" : Number(n).toFixed(d));
const signed = (n) => { const r = Math.round(n); return (r > 0 ? "+" : r < 0 ? "\u2212" : "") + Math.abs(r); };
const tone = (s) => (s >= 20 ? "bull" : s <= -20 ? "bear" : "neutral");
function labelFor(s) {
  if (s >= 60) return "Strong Bullish";
  if (s >= 20) return "Bullish";
  if (s > -20) return "Neutral";
  if (s > -60) return "Bearish";
  return "Strong Bearish";
}
function md(text) { // tiny, safe markdown: escape first, then **bold** and paragraphs
  return esc(text).split(/\n{2,}/).map((p) =>
    `<p>${p.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/\n/g, "<br>")}</p>`).join("");
}
const list = (el, items, day) => { el.innerHTML = (items || []).map((i) => `<li>${esc(localizeEt(i, day))}</li>`).join("") || "<li class='muted'>—</li>"; };

/* ---------------- time zone (gear menu) ----------------
   Every time on screen goes through these helpers, so changing the time zone or clock in Settings
   updates all of them. Market times written as "8:30 AM ET" (event times, AI text) are converted too. */
const prefs = { timezone: "America/Chicago", clock: "12h" };  // replaced by saved settings at start-up
const MARKET_TZ = "America/New_York";
function tzOffsetMs(ms, tz) {  // how far `tz`'s wall clock is ahead of UTC at instant `ms`
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: tz, hourCycle: "h23", year: "numeric",
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" })
    .formatToParts(new Date(ms)).map((x) => [x.type, x.value]));
  return Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour % 24, +p.minute, +p.second) - Math.floor(ms / 1000) * 1000;
}
const timeOpts = () => ({ timeZone: prefs.timezone, hour: "numeric", minute: "2-digit", hour12: prefs.clock === "12h" });
const tzAbbr = (when = Date.now()) => new Intl.DateTimeFormat("en-US", { timeZone: prefs.timezone, timeZoneName: "short" })
  .formatToParts(new Date(when)).find((x) => x.type === "timeZoneName")?.value || "";
const fmtTime = (when, withZone = false) => new Date(when).toLocaleTimeString("en-US", timeOpts()) + (withZone ? ` ${tzAbbr(when)}` : "");
const fmtDateTime = (when) => new Date(when).toLocaleString("en-US", { ...timeOpts(), month: "numeric", day: "numeric", year: "numeric" }) + ` ${tzAbbr(when)}`;
const dayIn = (tz, when = Date.now()) => new Intl.DateTimeFormat("en-CA", { timeZone: tz }).format(new Date(when));  // YYYY-MM-DD
function etToMs(dayIso, h, m) {  // a New York wall-clock time on a given day -> instant
  const [y, mo, d] = dayIso.split("-").map(Number);
  const guess = Date.UTC(y, mo - 1, d, h, m);
  return guess - tzOffsetMs(guess, MARKET_TZ);
}
function localizeEt(text, dayIso) {  // "8:30 AM ET" -> "7:30 AM CST" (or whatever zone is chosen)
  if (!text) return text ?? "";
  if (prefs.timezone === MARKET_TZ && prefs.clock === "12h") return text;
  return String(text).replace(/\b(\d{1,2}):(\d{2})\s*([AP])\.?M\.?\s*(?:ET|EST|EDT)\b/gi, (_, h, m, ap) => {
    const hh = (+h % 12) + (ap.toUpperCase() === "P" ? 12 : 0);
    return fmtTime(etToMs(dayIso || dayIn(MARKET_TZ), hh, +m), true);
  });
}
async function api(path, opts) {
  const r = await fetch(path, { cache: "no-store", ...opts });  // always the program's latest data
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}

/* ---------------- tabs ---------------- */
document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x === b));
  document.querySelectorAll(".tabpane").forEach((p) => p.classList.toggle("active", p.id === `tab-${b.dataset.tab}`));
  if (b.dataset.tab === "spy" && state.dash) renderSpy(state.dash.technicals);
  if (b.dataset.tab === "calendar") loadCalendar();
  if (b.dataset.tab === "history" || b.dataset.tab === "learning") loadHistory();
}));

function gotoTab(name) { document.querySelector(`.tab[data-tab="${name}"]`)?.click(); }
document.addEventListener("click", (ev) => {
  const g = ev.target.closest("[data-goto]");
  if (g) gotoTab(g.dataset.goto);
});

const state = { dash: null, cal: null, calMonth: null };

/* ---------------- dashboard ---------------- */
async function loadDashboard() {
  try {
    const d = await api("/api/dashboard");
    state.dash = d;
    $("errorBanner").hidden = true;
    if (!d.demo_mode && d.technicals.data_source === "demo") {
      showError("Live SPY data could not be downloaded – the SPY numbers shown are SAMPLE data. Check your internet connection.");
    }
    renderDashboard(d);
    if (document.querySelector('.tab.active').dataset.tab === "spy") renderSpy(d.technicals);
    if (["history", "learning"].includes(document.querySelector('.tab.active').dataset.tab)) loadHistory();  // keeps the "so far" grade current
  } catch (e) {
    showError(`Could not load dashboard: ${e.message}`);
  }
}

function setScore(el, s) {
  el.textContent = signed(s);
  el.className = el.className.replace(/\b(bull|bear|neutral)-text\b/g, "").trim() + ` ${tone(s)}-text`;
}

/* Dashboard time period: which chart's technical score the day score and options posture use.
   The learned mix of all three charts is the default and the one saved as the day's prediction. */
let dashSpan = localStorage.getItem("dashSpan") || "mix";
const mixText = (mix) => ["1d", "5d", "120"].filter((s) => mix?.[s] != null)
  .map((s) => `${FRAME_INFO[s].name} ${Math.round(mix[s] * 100)}%`).join(" · ");
function dashView(d) {
  const v = d.views?.[dashSpan];
  if (dashSpan === "mix" || !v) {
    const m = d.views?.mix;
    return { span: "mix", missing: dashSpan !== "mix" && !v, o: d.overall, b: d.bias,
      techLabel: m ? `${m.technical_label} · ${m.trend}` : `${d.technicals.label} · ${d.technicals.trend}` };
  }
  return { span: dashSpan, missing: false, b: v.bias, techLabel: `${v.technical_label} · ${v.trend}`,
    o: { ...d.overall, score: v.overall.score, label: v.overall.label, technical_score: v.technical_score, alignment: v.overall.alignment } };
}
document.querySelectorAll("#dashSpan button").forEach((b) => b.addEventListener("click", () => {
  dashSpan = b.dataset.span;
  localStorage.setItem("dashSpan", dashSpan);
  if (state.dash) renderDashboard(state.dash);
}));

// Volatility regime (are options cheap or expensive?) and the market's own expected move (the ATM straddle).
const PREMIUM_TEXT = { rich: "Options rich", cheap: "Options cheap", fair: "Options fairly priced", unknown: "Premium unknown" };
const TERM_TEXT = { contango: "calm curve (contango)", flat: "flat curve", backwardation: "INVERTED curve – stress", unknown: "" };
/* Overnight futures, Asia, Europe, oil, gold, the dollar, the 10-year yield, bitcoin: grouped, with
   each market's change from its previous close (yields in basis points). */
/* Dealer gamma, walls, max pain, put/call and skew, estimated from the free SPY option chain. */
function renderPositioning(p) {
  $("posCard").hidden = !p?.regime;
  if (!p?.regime) return;
  const bn = (x) => `${x >= 0 ? "+" : "−"}$${fmt(Math.abs(x), 1)}B`;
  const row = (label, tip, val, cls = "") => `<tr><td>${label}${info(tip)}</td><td class="num"><strong class="${cls}">${val}</strong></td></tr>`;
  const long = p.regime === "long";
  $("posTable").innerHTML = [
    row("Dealer gamma", "Long gamma: dealers sell rallies and buy dips, which damps moves and pins SPY near big strikes. Short gamma: they chase moves, so moves can run further and faster. In dollars of SPY they'd trade for a 1% move.",
      `${long ? "Long" : "Short"} · ${bn(p.net_gex_bn)}`, long ? "bull-text" : "bear-text"),
    p.flip ? row("Gamma flip", "The SPY price where dealer gamma changes sign. Above it is the calmer side, below it the jumpier side.",
      `${fmt(p.flip, 0)} <span class="muted">(SPY ${p.above_flip ? "above" : "below"})</span>`) : "",
    p.call_wall ? row("Call wall", "The strike above SPY with the most call gamma. Often acts as resistance for short-dated trading.", fmt(p.call_wall, 0)) : "",
    p.put_wall ? row("Put wall", "The strike below SPY with the most put gamma. Often acts as support.", fmt(p.put_wall, 0)) : "",
    p.max_pain ? row("Max pain", `The price where the ${p.max_pain_expiry} options would pay out the least in total. SPY sometimes drifts toward it into expiry.`, fmt(p.max_pain, 0)) : "",
    p.pcr_oi != null ? row("Put/call ratio", "Puts against calls by open interest (and today's volume). Very high = heavily hedged or fearful; low = complacent.",
      `${fmt(p.pcr_oi, 2)}${p.pcr_volume != null ? ` <span class="muted">· vol ${fmt(p.pcr_volume, 2)}</span>` : ""}`) : "",
    p.skew != null ? row("Put skew", "How much more a put 1.5% out of the money costs than the same-distance call, in volatility points. Higher = more demand for crash protection.",
      `${p.skew >= 0 ? "+" : ""}${fmt(p.skew, 1)} pts`) : "",
  ].join("");
  const st = p.strikes || [];
  const max = Math.max(...st.map((s) => Math.abs(s.net)), 1);
  const near = st.length ? st.reduce((a, b) => (Math.abs(b.strike - p.spot) < Math.abs(a.strike - p.spot) ? b : a)).strike : null;
  const mark = (k) => [k === p.call_wall && "call wall", k === p.put_wall && "put wall", k === p.max_pain && "max pain"].filter(Boolean).join(", ");
  $("posChart").innerHTML = st.length ? `<div class="gex-head muted small"><span>← dealers short gamma</span><span>Net gamma by strike</span><span>long gamma →</span></div>
    <div class="gex">${st.slice().reverse().map((s) => {
      const w = (Math.abs(s.net) / max) * 50, tag = mark(s.strike);
      const tip = `${fmt(s.strike, 0)}: net ${bn(s.net / 1e9)} per 1% · call OI ${s.call_oi.toLocaleString()} · put OI ${s.put_oi.toLocaleString()}${tag ? ` · ${tag}` : ""}`;
      return `<div class="gex-row${s.strike === near ? " spot" : ""}" title="${esc(tip)}"><span class="gex-k">${fmt(s.strike, 0)}</span>
        <span class="gex-track"><span class="gex-bar ${s.net >= 0 ? "pos" : "neg"}" style="${s.net >= 0 ? `left:50%` : `right:50%`};width:${w}%"></span></span>
        <span class="gex-tag muted">${s.strike === near ? "◀ SPY" : esc(tag)}</span></div>`;
    }).join("")}</div>` : "";
  $("posNote").textContent = "Estimated from the free SPY option chain (expiries in the next 7 days). Open interest is the previous day's, and it can't tell who bought or sold, so treat these as guides, not certainties.";
  $("posAsOf").textContent = p.fetched_at ? `${p.source === "demo" ? "sample · " : ""}${fmtTime(p.fetched_at)}` : "";
}

/* The dashboard's one-card summary of the Markets page. */
function renderGlance(t) {
  const items = [];
  const v = t.vol_regime, p = t.positioning, b = t.breadth;
  const w = Object.fromEntries((t.world?.markets || []).map((r) => [r.symbol, r]));
  const col = (x) => (x > 0 ? "bull" : x < 0 ? "bear" : "muted");
  if (w["ES=F"] || w["NQ=F"]) {
    items.push(["Futures", [["ES=F", "S&P"], ["NQ=F", "Nasdaq"]].filter(([s]) => w[s])
      .map(([s, n]) => `${n} <strong class="${col(w[s].change_pct)}-text">${pct2(w[s].change_pct)}</strong>`).join(" · ")]);
  }
  if (v) items.push(["VIX", `<strong>${fmt(v.vix, 1)}</strong>${v.premium ? ` · ${esc(PREMIUM_TEXT[v.premium] || v.premium)}` : ""}`]);
  if (p?.regime) {
    items.push(["Dealer gamma", `<strong class="${p.regime === "long" ? "bull" : "bear"}-text">${p.regime === "long" ? "Long (calmer)" : "Short (jumpier)"}</strong>`
      + (p.put_wall && p.call_wall ? ` · walls ${fmt(p.put_wall, 0)} / ${fmt(p.call_wall, 0)}` : "")]);
  }
  const q = b?.quotes || {}, syms = Object.keys(b?.weights || {}).filter((s) => q[s]);
  if (syms.length) {
    const up = syms.filter((s) => q[s].change_pct > 0).length;
    items.push(["Top 10 holdings", `<strong class="${col(up - syms.length / 2)}-text">${up} of ${syms.length} up</strong>`]);
  }
  $("glanceCard").hidden = !items.length;
  $("glance").innerHTML = items.map(([k, val]) => `<div class="glance-row"><span class="muted">${k}</span><span>${val}</span></div>`).join("");
}

/* ---------------- data health (header) ---------------- */
function renderHealth(h) {
  const b = $("healthBtn");
  b.hidden = !h || h.demo;
  if (!h || h.demo) return;
  const st = h.problems ? "bad" : h.watching ? "watch" : h.last_check ? "ok" : "none";
  b.className = `health-btn ${st}`;
  $("healthText").textContent = h.problems ? `${h.problems} data problem${h.problems === 1 ? "" : "s"}`
    : h.watching ? "Checking data…" : h.last_check ? "Data OK" : "Data not checked yet";
  b.title = h.problems ? `Data problems: ${h.names.join(", ")}. Click for details.`
    : "Data health: every data source is checked after each update and scan. Click for details.";
}

const HEALTH_TEXT = { ok: "OK", problem: "Problem", watching: "Failed once – rechecking", skip: "Not checked now", unknown: "Not checked yet" };
function healthHtml(d) {
  const rows = (d.checks || []).map((c) => `<div class="health-row ${esc(c.status)}">
    <div class="health-line"><span><i class="health-dot ${esc(c.status)}"></i>${esc(c.name)}</span>
      <strong class="health-status ${esc(c.status)}">${esc(HEALTH_TEXT[c.status] || c.status)}</strong></div>
    <div class="muted small">${esc(c.detail || "")}${c.status === "problem" && c.first_bad ? ` · since ${esc(fmtDateTime(c.first_bad))}` : ""}${c.last_ok && c.status !== "ok" ? ` · last OK ${esc(fmtDateTime(c.last_ok))}` : ""}</div></div>`).join("");
  const log = (d.log || []).slice(0, 10).map((l) => `<li><span class="muted">${esc(fmtDateTime(l.at))}</span>
    <strong class="${l.event === "fixed" ? "bull" : "bear"}-text">${l.event === "fixed" ? "Fixed" : "Problem"}</strong>
    ${esc((d.checks || []).find((c) => c.key === l.key)?.name || l.key)}: ${esc(l.detail || "")}</li>`).join("");
  return `<h3 id="modalTitle">Data health</h3>
    <p class="muted small">After every quick update and full scan the app checks that each free data source still delivers sensible numbers. A check that fails twice in a row (or for 45 minutes) is a problem: your phone gets an alert${settingsData?.notify_topic ? "" : " (once a notification topic is set in Settings)"}, and another when it's fixed. Copy the report and send it to get it fixed.</p>
    <div class="health-list">${rows || `<div class="muted">No checks have run yet. Press Check now.</div>`}</div>
    <div class="set-buttons">
      <button type="button" class="btn" id="healthCheck">Check now</button>
      <button type="button" class="btn" id="healthCopy">Copy report</button>
      <span class="muted small" id="healthNote">${d.last_check ? `Last checked ${esc(fmtDateTime(d.last_check))}` : ""}</span></div>
    ${log ? `<h4>Recent problems and fixes</h4><ul class="health-log small">${log}</ul>` : ""}`;
}

let healthData = null;
async function openHealth(anchor) {
  try { healthData = await api("/api/health"); } catch (e) { showError(e.message); return; }
  $("modalBody").innerHTML = healthHtml(healthData);
  showModal(anchor);
}
$("healthBtn").onclick = () => openHealth($("healthBtn"));
$("modalBody").addEventListener("click", async (ev) => {
  if (ev.target.id === "healthCopy") {
    try { await navigator.clipboard.writeText(healthData.report); $("healthNote").textContent = "Report copied."; }
    catch { $("healthNote").textContent = "Couldn't copy: select the text below instead."; $("healthNote").insertAdjacentHTML("afterend", `<pre class="health-report">${esc(healthData.report)}</pre>`); }
  }
  if (ev.target.id === "healthCheck") {
    ev.target.disabled = true;
    $("healthNote").textContent = "Checking every data source (takes a few seconds)…";
    try {
      healthData = await api("/api/health/check", { method: "POST" });
      $("modalBody").innerHTML = healthHtml(healthData);
      renderHealth(healthData);
    } catch (e) { $("healthNote").textContent = `Check failed: ${e.message}`; ev.target.disabled = false; }
  }
});

function renderWorld(w) {
  const rows = w?.markets || [];
  $("worldCard").hidden = !rows.length;
  if (!rows.length) return;
  let group = "";
  $("worldTable").innerHTML = rows.map((r) => {
    const head = r.group !== group ? `<tr class="group-row"><td colspan="3">${esc(r.group)}</td></tr>` : "";
    group = r.group;
    const ch = r.kind === "yield" ? r.change_bp : r.change_pct;
    const tone_ = r.kind === "yield" ? (ch < 0 ? "bull" : ch > 0 ? "bear" : "muted") : (ch > 0 ? "bull" : ch < 0 ? "bear" : "muted");
    const val = r.kind === "yield" ? `${fmt(r.price, 2)}%` : fmt(r.price, r.price >= 1000 ? 0 : 2);
    const chText = r.kind === "yield" ? `${ch >= 0 ? "+" : ""}${fmt(ch, 0)} bp` : pct2(ch);
    return `${head}<tr title="${esc(r.name)} · previous close ${fmt(r.prev_close, 2)}${r.time ? ` · last trade ${esc(fmtDateTime(r.time))}` : ""}">
      <td>${esc(r.name)}${r.stale ? `<div class="muted small">old: last trade ${esc(fmtDateTime(r.time))}</div>` : ""}</td><td class="num">${val}</td>
      <td class="num"><strong class="${r.stale ? "muted" : tone_}-text">${chText}</strong></td></tr>`;
  }).join("");
  $("worldAsOf").textContent = w.fetched_at ? `${w.source === "demo" ? "sample · " : ""}${fmtTime(w.fetched_at)}` : "";
}

/* The 10 biggest SPY holdings: price and today's move (pre-market included), biggest first. */
function renderHoldings(b) {
  const q = b?.quotes || {};
  const syms = Object.keys(b?.weights || {}).filter((s) => q[s]);
  $("holdingsCard").hidden = !syms.length;
  if (!syms.length) return;
  const w = b.weights, total = syms.reduce((a, s) => a + w[s], 0);
  $("holdingsTable").innerHTML = syms.map((s) => {
    const c = q[s].change_pct;
    return `<tr title="${esc(b.names?.[s] || s)} · about ${fmt(w[s], 1)}% of SPY · previous close ${fmt(q[s].prev_close, 2)}">
      <td><strong>${esc(s)}</strong> <span class="muted small">${esc(b.names?.[s] || "")}</span></td>
      <td class="num">$${fmt(q[s].price, 2)}</td>
      <td class="num"><strong class="${c > 0 ? "bull" : c < 0 ? "bear" : "muted"}-text">${pct2(c)}</strong></td></tr>`;
  }).join("");
  const avg = syms.reduce((a, s) => a + q[s].change_pct * w[s], 0) / total;
  const up = syms.filter((s) => q[s].change_pct > 0).length;
  $("holdingsNote").innerHTML = [`Together (size-weighted): <strong class="${avg >= 0 ? "bull" : "bear"}-text">${pct2(avg)}</strong> · ${up} of ${syms.length} up`,
    b.rsp_change_pct != null ? `Typical S&P stock (RSP): ${pct2(b.rsp_change_pct)}` : "",
    b.yield_change_bp != null ? `${esc(b.yield_name || "2-year")} yield ${fmt(b.yield, 2)}% (${b.yield_change_bp >= 0 ? "+" : ""}${fmt(b.yield_change_bp, 0)} bp)` : ""]
    .filter(Boolean).join(" · ");
  $("holdingsAsOf").textContent = b.fetched_at ? `${b.source === "demo" ? "sample · " : ""}${fmtTime(b.fetched_at)}` : "";
}

function renderVol(t) {
  const v = t.vol_regime, s = t.straddle;
  $("volCard").hidden = !v && !s;
  if (!v && !s) return;
  $("volHead").innerHTML = v ? `<span class="vol-chip ${esc(v.premium)}">${esc(PREMIUM_TEXT[v.premium] || v.premium)}</span>
    ${v.term !== "unknown" ? `<span class="vol-chip term-${esc(v.term)}">${esc(TERM_TEXT[v.term])}</span>` : ""}` : "";
  $("volPosture").textContent = v?.posture || "";
  const row = (k, val, tip) => val == null ? "" : `<tr title="${esc(tip || "")}"><td>${esc(k)}</td><td><strong>${val}</strong></td></tr>`;
  $("volTable").innerHTML = v ? [
    row("VIX (implied, 30 days)", `${fmt(v.vix, 1)}${v.vix_rank != null ? ` <span class="muted small">${v.vix_rank}% of 1-yr range</span>` : ""}`,
      `1-year range ${v.vix_range_1y?.[0]}–${v.vix_range_1y?.[1]}`),
    row("SPY realized vol (20 / 10 days)", v.rv20 != null ? `${fmt(v.rv20, 1)} / ${v.rv10 != null ? fmt(v.rv10, 1) : "–"}` : null,
      "How much SPY actually moved, annualized like VIX"),
    row("VIX minus realized", v.iv_rv_spread != null ? `${v.iv_rv_spread >= 0 ? "+" : ""}${fmt(v.iv_rv_spread, 1)} pts <span class="muted small">normal +2 to +4</span>` : null,
      "4+ points = options rich; 0 or less = cheap"),
    row("VIX9D · VIX · VIX3M", v.vix9d != null || v.vix3m != null ? `${v.vix9d != null ? fmt(v.vix9d, 1) : "–"} · ${fmt(v.vix, 1)} · ${v.vix3m != null ? fmt(v.vix3m, 1) : "–"}` : null,
      "Normally rising left to right; VIX above VIX3M = stress"),
    row("VVIX", v.vvix != null ? fmt(v.vvix, 0) : null, "Volatility of VIX; 110+ = VIX itself can jump"),
  ].join("") : "";
  const exp = s ? new Date(s.expiry + "T12:00:00").toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" }) : "";
  $("volMove").innerHTML = s ? `<div class="vol-move">Market's expected move to the <strong>${esc(exp)}</strong> expiry (${esc(TRADE_STYLE_NAMES[s.style] || s.style)}):
      <strong>±$${fmt(s.move, 2)}</strong> (±${fmt(s.move_pct, 2)}%) → ${fmt(s.range[0], 2)} – ${fmt(s.range[1], 2)}</div>
      <div class="muted small">${fmt(s.strike, 0)} straddle: call $${fmt(s.call, 2)} + put $${fmt(s.put, 2)}${s.priced_by === "last" ? " (last trades)" : s.priced_by === "demo" ? " (sample)" : " (bid/ask mid)"}${s.iv ? ` · IV ${fmt(s.iv, 1)}%` : ""}.
      ${s.vix_move ? `VIX-based estimate for the same time: ±$${fmt(s.vix_move, 2)} – the straddle is ${esc(s.verdict)}.` : ""}
      ${s.stale ? " Prices are from the last session; they refresh after the open." : ""}</div>` : "";
  $("volAsk").dataset.ask = "Walk me through the volatility card: are options cheap or expensive right now, what does the term structure say, "
    + "and what is the market's expected move to my expiry? What kind of options trade fits that?";
}

function renderDashboard(d) {
  const view = dashView(d);
  const o = view.o, t = d.technicals, b = view.b;
  document.querySelectorAll("#dashSpan button").forEach((x) => {
    x.classList.toggle("active", x.dataset.span === dashSpan);
    x.setAttribute("aria-selected", x.dataset.span === dashSpan);
    const v = d.views?.[x.dataset.span];
    x.title = v ? `Day score ${signed(v.overall.score)} using the ${FRAME_INFO[x.dataset.span].name} technical score (${signed(v.technical_score)})` : "Not enough data yet";
  });
  const style = TRADE_STYLE_NAMES[d.overall.trade_style] || "";
  $("dashSpanNote").textContent = view.missing
    ? `Not enough ${FRAME_INFO[dashSpan].bars} yet – showing the learned mix.`
    : dashSpan === "mix" ? `Learned mix of the three charts (${mixText(d.overall.chart_mix)}), tuned for ${style} – this is what Score History saves and grades.`
    : dashSpan === "120" ? "Daily chart only, with learned weights. Score History saves the learned mix."
    : `Uses only the ${FRAME_INFO[dashSpan].name} chart's technical score (${FRAME_INFO[dashSpan].bars}, plain weights). Score History saves the learned mix.`;
  $("asOf").textContent = `As of ${fmtDateTime(d.as_of)} · ${d.market_open_today ? "Market open today" : "Market closed today"} · AI: ${d.model}`;
  $("modeBadge").hidden = !d.demo_mode;

  setScore($("overallScore"), o.score);
  // What the score is about: the 1 Week view reads the week, 120 Sessions the longer trend; the
  // learned mix follows the trading style (a week for weeklies, the day otherwise).
  const period = view.span === "5d" || (view.span === "mix" && d.overall.trade_style === "weekly") ? "week"
    : view.span === "120" ? "120-session trend" : "day";
  $("overallTitle").textContent = view.span === "120" ? "Overall 120-session score" : `Overall ${period} score`;
  $("overallLabel").textContent = `${o.label} ${period}`;
  $("overallLabel").className = `verdict-label ${tone(o.score)}-text`;
  $("verdictCard").className = `card verdict ${tone(o.score) === "neutral" ? "" : tone(o.score)}`;
  $("overallWeights").textContent = `News ${Math.round(o.weights.news * 100)}% · Technicals ${Math.round(o.weights.technicals * 100)}%`
    + (o.learning_updates ? ` · learned from ${o.learning_updates} day${o.learning_updates === 1 ? "" : "s"}` : "");
  $("gaugeMarker").style.left = `${(o.score + 100) / 2}%`;
  $("overallAsk").dataset.ask = view.span === "mix"
    ? `Why is today's overall ${period} score ${signed(o.score)} with the learned chart mix? Walk me through the news score and how the three charts were mixed into the technical score.`
    : `Why is today's overall ${view.span === "120" ? "120-session" : period} score ${signed(o.score)} on the ${FRAME_INFO[view.span].name} time period? `
    + `Walk me through the news score and the ${FRAME_INFO[view.span].name} technical score.`;
  $("alignment").className = `alignment ${o.alignment.status}`;
  $("alignment").textContent = o.alignment.text;
  const n = d.new_forecast, sp = d.saved_prediction, f = sp?.forecast;
  $("todayForecast").hidden = !f && !n;
  if (f || n) {
    const r = f?.result;
    const line = (x) => `<div><span class="${x.direction === "up" ? "bull" : x.direction === "down" ? "bear" : "muted"}-text"><strong>${ARROW[x.direction]} ${esc(x.direction)} ${pct2(x.change_pct)}</strong></span>
        → close <strong>${fmt(x.close, 2)}</strong> <span class="muted small">· likely ${fmt(x.range[0], 2)}–${fmt(x.range[1], 2)}${x.prob_up != null ? ` · ${x.prob_up}% chance up` : ""}</span></div>`;
    $("todayForecast").innerHTML = `${f ? `<div class="card-title">${n ? "Original forecast" : "Today's close forecast"} <span class="muted small">· saved ${esc(fmtTime(f.made_at))}</span></div>
      ${line(f)}
      ${r ? `<div class="small">Closed ${fmt(r.close, 2)} (${pct2(r.actual_pct)}) – <span class="hit ${r.direction_hit ? "yes" : "no"}">${r.direction_hit ? "✓ right" : "✗ wrong"}</span></div>`
        : `<div class="muted small">SPY now ${fmt(t.price, 2)} (${pct2(t.change_pct)}). Graded at the close in Score History.</div>`}` : ""}
      ${n ? `<div class="new-forecast"><div class="card-title">New prediction <span class="muted small">· latest scan, ${esc(fmtTime(n.made_at))}</span>${info("Made by the latest full scan from the newest news, charts and price. The next scan replaces it. It isn't saved to Score History or graded: only the original forecast is")}</div>
      ${line(n)}
      ${n.drivers?.length ? `<div class="muted small">${esc(n.drivers.slice(0, 2).join(" · "))}</div>` : ""}</div>` : ""}`;
  }

  setScore($("newsScore"), o.news_score);
  $("newsLabel").textContent = labelFor(o.news_score);
  $("briefAge").textContent = d.brief
    ? `Scanned ${fmtDateTime(d.brief.generated_at)}${d.brief_stale ? " · STALE – run a new scan" : ""}`
    : "No scan yet – click “Run full scan”";
  setScore($("techScore"), o.technical_score);
  $("techLabel").textContent = view.techLabel;
  $("techTitle0").textContent = `SPY technicals · ${FRAME_INFO[view.span].name}`;
  const ext = extendedQuote(t);
  $("spyQuote").innerHTML = `SPY <strong>${fmt(t.price, 2)}</strong> ${chg(t.change_pct)}${t.data_source === "demo" ? " · sample data" : ""}`
    + (ext ? `<br>${ext}` : "") + (t.quote?.fetched_at ? `<br>Prices fetched ${esc(clock(t.quote.fetched_at))}` : "");

  $("biasText").textContent = b.bias;
  $("biasText").className = `${tone(o.score)}-text`;
  $("biasConf").textContent = `Confidence ${b.confidence}%`;
  $("biasIdea").textContent = b.idea;
  const em = b.expected_move;
  $("expMove").innerHTML = em
    ? `VIX-based expected move today: <strong>±$${fmt(em.daily, 2)}</strong> (${fmt(em.daily_range[0], 2)} – ${fmt(em.daily_range[1], 2)}) · week ±$${fmt(em.weekly, 2)}`
    : "";
  renderVol(t);
  renderHoldings(t.breadth);
  renderWorld(t.world);
  renderHealth(state.dash?.health);
  renderGlance(t);
  renderPositioning(t.positioning);
  list($("biasCautions"), b.cautions);
  if (!b.cautions.length) $("biasCautions").innerHTML = "";
  $("biasDisclaimer").textContent = b.disclaimer;

  const br = d.brief;
  const brDay = br ? dayIn(MARKET_TZ, br.generated_at) : null;
  $("summary").innerHTML = br ? md(localizeEt(br.summary, brDay)) : "<p class='muted'>Run a full scan to collect today's news and have your local Ollama model score it and write a briefing.</p>";
  list($("takeaways"), br?.key_takeaways, brDay);
  list($("watchToday"), br?.watch_today, brDay);
  list($("risks"), br?.risks, brDay);

  renderEvents($("eventsToday"), d.events_today, false, "No scheduled events today.");
  renderEvents($("upcoming"), d.upcoming_high_impact, true, "Nothing high-impact in the next 14 days (refresh the calendar).");
  renderCategories(br?.categories || []);
  renderNewsWatch(d);
}

/* ---------------- quick update / news since the scan ---------------- */
const clock = (iso) => fmtTime(iso);
const ago = (iso) => {
  const m = Math.round((Date.now() - new Date(iso)) / 60000);
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.floor(m / 60)} h ${m % 60} min ago` : fmtDateTime(iso);
};

function renderNewsWatch(d) {
  const w = d.news_watch, q = d.quick, br = d.brief;
  const every = q.interval_minutes > 0 ? `Quick update every ${q.interval_minutes} min (no AI)` : "Automatic quick update is off";
  $("quickInfo").textContent = `${every}${q.last_run ? ` · last ${clock(q.last_run)}` : ""}${q.error ? ` · last one failed: ${q.error}` : ""}`;
  renderQuick(q);
  if (!br) {
    $("newsWatch").innerHTML = "<p class='muted small'>Run a full scan first; quick updates then watch for headlines published after it.</p>";
    $("newsWatchList").innerHTML = "";
    return;
  }
  if (!w) {
    $("newsWatch").innerHTML = `<p class='muted small'>Full scan ${ago(br.generated_at)}. No headline check since then yet – click “Quick update” to check now.</p>`;
    $("newsWatchList").innerHTML = "";
    return;
  }
  const n = w.total_new;
  $("newsWatch").innerHTML = `<div><span class="watch-count ${n ? "" : "muted"}">${n}</span>new headline${n === 1 ? "" : "s"} since the ${esc(clock(br.generated_at))} scan</div>
    <div class="muted small">Checked ${esc(ago(w.checked_at))}${w.failed_sources ? ` · ${w.failed_sources} source${w.failed_sources === 1 ? "" : "s"} unavailable` : ""}.
    ${n >= 8 ? "<strong>A lot has changed – consider a full scan to re-score.</strong>" : n ? "Scores still reflect the last full scan." : "Nothing new; the scores are current."}</div>`;
  const cats = Object.entries(w.categories).filter(([, c]) => c.count).sort((a, b) => b[1].count - a[1].count);
  $("newsWatchList").innerHTML = cats.map(([k, c]) =>
    `<li class="clickable" data-watch="${esc(k)}" tabindex="0" role="button"><span>${esc(c.name)}</span><span class="n">+${c.count}</span></li>`).join("");
}

function newHeadlinesHtml(key) {
  const c = state.dash?.news_watch?.categories?.[key];
  if (!c?.count) return "";
  const links = c.items.map((i) => `<a href="${safeUrl(i.url)}" target="_blank" rel="noopener noreferrer">${esc(i.title)}
    <span class="when">· ${esc(i.source)} · ${esc(ago(i.published))}</span></a>`).join("");
  return `<h4>New since the last full scan (${c.count})</h4><div class="links">${links}</div>
    ${c.count > c.items.length ? `<p class="muted small">Showing the newest ${c.items.length}.</p>` : ""}
    <p class="muted small">Not scored yet – the score above is from the last full scan.</p>`;
}

function openWatch(key, anchor) {
  const c = state.dash.news_watch.categories[key];
  const cat = state.dash.brief?.categories?.find((x) => x.key === key);
  $("modalBody").innerHTML = `
    <div class="meta"><span>Quick update</span><span>· no AI</span></div>
    <h3 id="modalTitle">${esc(c.name)}${cat ? ` <span class="${tone(cat.score)}-text">${signed(cat.score)}</span>` : ""}</h3>
    ${cat ? `<div class="numbers">Last full-scan read: ${esc(cat.headline)}</div>` : ""}
    ${newHeadlinesHtml(key)}`;
  showModal(anchor);
}

const QUICK_STEP_LABELS = { "Refreshing SPY prices": "Updating prices…", "Refreshing calendar": "Updating calendar…",
  "Grading past predictions": "Grading…", "Checking headlines": "Checking news…" };
function renderQuick(q) {
  $("quickBtn").disabled = !!q.running;  // a full scan doesn't block it: quick updates use no AI
  $("quickBtn").textContent = q.running ? (QUICK_STEP_LABELS[q.step] || "Updating…") : "Quick update";
}

let quickByUser = false;
async function quickUpdate() {
  try {
    await api("/api/quick-update", { method: "POST" });
    quickByUser = true;
    renderQuick({ running: true, step: "Starting" });
    kickStatus();
  } catch (e) { showError(e.message); }
}
$("quickBtn").onclick = quickUpdate;

// The actual result of an event that has happened (found by the full scan), e.g. "Actual +0.6% · forecast 0.3% · above forecast".
const VS_TEXT = { above: "above forecast", below: "below forecast", "in line": "in line with forecast" };
function resultLine(e) {
  const r = e.result;
  if (!r) return "";
  const parts = [`Actual ${r.actual}`, r.forecast ? `forecast ${r.forecast}` : null, r.previous ? `previous ${r.previous}` : null];
  return parts.filter(Boolean).join(" · ") + (VS_TEXT[r.vs_forecast] ? ` – ${VS_TEXT[r.vs_forecast]}` : "");
}
function resultChip(e) {
  const r = e.result;
  return r ? `<span class="res-chip ${esc((r.vs_forecast || "").replace(" ", "-"))}">${esc(r.actual)}</span>` : "";
}
const tracksResult = (e) => e.source === "econ-feed" || e.source === "yfinance";
function resultHtml(e) {
  const r = e.result;
  if (!r) {
    return tracksResult(e) ? `<h4>Result</h4><p class="muted small">${e.date < dayIn("America/New_York")
      ? "Not found yet – the next full scan looks it up again (for up to a week)."
      : "Once it's out, the next full scan adds the actual number here."}</p>` : "";
  }
  return `<h4>Result</h4><div class="numbers result-box">${resultChip(e)} ${esc(resultLine(e))}</div>
    ${r.summary ? `<p>${esc(r.summary)}</p>` : ""}
    <p class="muted small">Source: ${esc(r.source || "")}${r.found_at ? `, found ${esc(fmtDateTime(r.found_at))}` : ""}.
      ${(r.headlines || []).map((h) => h.url ? `<a href="${safeUrl(h.url)}" target="_blank" rel="noopener noreferrer">${esc(h.title)}</a>` : esc(h.title)).join(" · ")}</p>`;
}

function renderEvents(el, events, withDate, empty) {
  el.innerHTML = (events || []).map((e) => `
    <li class="clickable" ${evAttr(e)}><span class="when">${withDate ? esc(shortDate(e.date)) + "<br>" : ""}${esc(evTime(e))}</span>
      <span class="imp ${esc(e.importance)}">${esc(e.importance)}</span>
      <span>${esc(evText(e, e.title))} ${resultChip(e)}${e.result ? `<div class="small">${esc(resultLine(e))}</div>` : e.notes ? `<div class="muted small">${esc(evText(e, e.notes))}</div>` : ""}</span></li>`).join("")
    || `<li class="muted">${esc(empty)}</li>`;
}
const evTime = (e) => localizeEt(e.time_et || "", e.date);
const evText = (e, text) => localizeEt(text || "", e.date);
const shortDate = (iso) => new Date(iso + "T12:00:00").toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });

const briefText = (t) => localizeEt(t || "", state.dash?.brief ? dayIn(MARKET_TZ, state.dash.brief.generated_at) : null);
const newCount = (key) => state.dash?.news_watch?.categories?.[key]?.count || 0;

function renderCategories(cats) {
  const el = $("categories");
  if (!cats.length) { el.innerHTML = "<div class='muted'>No category scores yet.</div>"; return; }
  el.innerHTML = cats.map((c) => {
    const w = Math.abs(c.score) / 2;
    return `<div class="card cat ${c.quiet ? "is-quiet" : ""}" tabindex="0">
      <div class="cat-head"><span class="cat-name">${esc(c.name)}${modeTag(c)}${newCount(c.key) ? `<span class="new-badge" title="New headlines since the last full scan">+${newCount(c.key)} new</span>` : ""}</span>
        <span class="cat-score ${c.quiet ? "muted" : tone(c.score) + "-text"}">${c.quiet ? "–" : signed(c.score)}</span></div>
      <div class="div-bar" title="${c.quiet ? "Quiet: not counted in the news score" : `${signed(c.score)} on a -100..+100 scale`}"><div class="mid"></div>
        <div class="fill ${c.score >= 0 ? "pos" : "neg"}" style="width:${w}%"></div></div>
      <div class="cat-meta"><span>${c.quiet ? "Quiet – not counted" : labelFor(c.score)}</span><span>${c.quiet ? "" : `Confidence ${Math.round(c.confidence * 100)}%`}</span></div>
      <div class="cat-headline">${esc(briefText(c.headline))}</div></div>`;
  }).join("");
  el.querySelectorAll(".cat").forEach((card, i) => {
    card.setAttribute("role", "button");
    card.title = "Click for the full story and sources";
    const open = () => openCategory(cats[i], card);
    card.addEventListener("click", open);
    card.addEventListener("keydown", (ev) => { if (ev.key === "Enter") open(); });
  });
}

// How the full scan treated a category with scheduled releases (catalyst_schedule.py).
const MODE_TAGS = {
  release: ["Release day", "A scheduled release in this category today (or late yesterday): scored against its forecast"],
  off_day: ["Off day", "No scheduled release today: only genuinely new developments were scored"],
  quiet: ["Quiet", "No scheduled release and nothing new: left out of the news score"],
  normal: ["Calendar not current", "The calendar couldn't confirm today's releases, so this category was scored as usual"],
};
/* " · Only new news re-scored: Fed & rates, Geopolitics; 6 unchanged since 10:02 AM" */
function incrementalText(inc) {
  if (!inc) return "";
  const names = Object.fromEntries((state.dash?.brief?.categories || []).map((c) => [c.key, c.name]));
  const re = inc.rescored.map((k) => names[k] || k);
  return ` · Only new news re-scored: ${re.length ? re.join(", ") : "none"}; ${inc.carried.length} unchanged since ${fmtTime(inc.since)}`;
}
function modeTag(c) {
  const t = MODE_TAGS[c.mode];
  return t ? `<span class="time-tag mode-tag ${esc(c.mode)}" title="${esc(t[1])}">${esc(t[0])}</span>` : "";
}
function modeHtml(c) {
  const t = MODE_TAGS[c.mode];
  if (!t) return "";
  const bits = [c.mode === "release" && c.release_events?.length ? `Scheduled: ${c.release_events.join(", ")}.` : "",
    c.mode !== "release" && c.next_release ? `Next scheduled: ${c.next_release}.` : "",
    c.schedule_note || "", c.model_score != null ? `The AI scored it ${signed(c.model_score)}, under the off-day bar of ±20.` : ""].filter(Boolean);
  return `<p class="small">${modeTag(c)} ${esc(t[1])}. ${esc(bits.join(" "))}</p>`;
}

function openCategory(c, anchor) {
  const srcs = (c.sources || []).map((s) => `<a href="${safeUrl(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.title)}</a>`).join("");
  $("modalBody").innerHTML = `
    <div class="meta"><span>${esc(c.quiet ? "Quiet – not counted" : labelFor(c.score))}</span>${c.quiet ? "" : `<span>· Confidence ${Math.round(c.confidence * 100)}%</span>`}</div>
    <h3 id="modalTitle">${esc(c.name)} <span class="${c.quiet ? "muted" : tone(c.score) + "-text"}">${c.quiet ? "quiet" : signed(c.score)}</span></h3>
    ${modeHtml(c)}
    ${c.carried ? `<p class="small muted">No new headlines since ${esc(fmtTime(c.carried_from))}, so the last scan's score was kept (no AI call).</p>`
      : c.new_headlines ? `<p class="small muted">Updated by the AI for ${c.new_headlines} new headline${c.new_headlines === 1 ? "" : "s"} since the previous scan.</p>` : ""}
    <div class="numbers">${esc(briefText(c.headline))}</div>
    <h4>Why this score</h4>
    <p>${esc(briefText(c.rationale))}</p>
    ${c.key_events?.length ? `<h4>Key developments</h4><ul>${c.key_events.map((k) => `<li>${esc(briefText(k))}</li>`).join("")}</ul>` : ""}
    <h4>Sources</h4>
    ${srcs ? `<div class="links">${srcs}</div>` : `<p class="muted small">No source links for this category${state.dash?.brief?.demo ? " in demo data" : ""}.</p>`}
    ${newHeadlinesHtml(c.key)}
    <div class="bubble-ask">${c.quiet
      ? `<button type="button" class="ask-btn" data-ask="${esc(`Why is ${c.name} quiet today, and when is its next scheduled release?`)}">Ask AI why it's quiet</button>`
      : `<button type="button" class="ask-btn" data-ask="${esc(`Why did you score ${c.name} ${signed(c.score)}?`)}">Ask AI why it scored ${signed(c.score)}</button>`}</div>`;
  showModal(anchor);
}

/* ---------------- charts (plain SVG) ---------------- */
const tip = $("tooltip");
function showTip(html, x, y) {
  tip.innerHTML = html; tip.hidden = false;
  const w = tip.offsetWidth;
  tip.style.left = `${Math.min(x + 14, window.innerWidth - w - 8)}px`;
  tip.style.top = `${y + 14}px`;
}
const hideTip = () => { tip.hidden = true; };

/** Line chart: series = [{key, label, color, width}], rows = [{date, ...values}] */
function lineChart(el, rows, series, { zeroLine = false, yDomain = null, valueFmt = (v) => fmt(v, 2),
  xTicks = null, tipTitle = (r) => r.date, hlines = [], shade = null, separators = [] } = {}) {
  const W = el.clientWidth || 600, H = el.clientHeight || 300;
  const m = { l: 48, r: 12, t: 8, b: 24 };
  if (!rows.length) { el.innerHTML = "<div class='muted small'>No data yet.</div>"; return; }
  const vals = rows.flatMap((r) => series.map((s) => r[s.key])).filter((v) => v !== null && v !== undefined)
    .concat(hlines.map((h) => h.value).filter((v) => v != null));
  let [lo, hi] = yDomain || [Math.min(...vals), Math.max(...vals)];
  if (!yDomain) { const pad = (hi - lo) * 0.06 || 1; lo -= pad; hi += pad; }
  const x = (i) => m.l + (rows.length === 1 ? (W - m.l - m.r) / 2 : (i / (rows.length - 1)) * (W - m.l - m.r));
  const y = (v) => m.t + (1 - (v - lo) / (hi - lo)) * (H - m.t - m.b);
  const ticks = 4, grid = [];
  for (let i = 0; i <= ticks; i++) {
    const v = lo + (i / ticks) * (hi - lo);
    grid.push(`<line x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}"/>`);
    const dec = hi - lo < 4 ? 2 : hi - lo < 20 ? 1 : 0;  // tight intraday ranges need decimals
    grid.push(`<text x="${m.l - 6}" y="${y(v) + 4}" text-anchor="end">${v.toFixed(dec)}</text>`);
  }
  const ticks_ = xTicks ? xTicks(rows) : [0, Math.floor(rows.length / 2), rows.length - 1]
    .filter((v, i, a) => a.indexOf(v) === i).map((i) => ({ i, text: rows[i].date.slice(5) }));
  const xl = ticks_.map(({ i, text }, k) => {
    const anchor = k === 0 && x(i) < m.l + 30 ? "start" : x(i) > W - m.r - 30 ? "end" : "middle";
    return `<text x="${x(i)}" y="${H - 6}" text-anchor="${anchor}">${esc(text)}</text>`;
  }).join("");
  // Shaded stretches (e.g. pre-market / after-hours) and vertical separators (e.g. between days).
  let shades = "";
  if (shade) {
    let start = null;
    const step = rows.length > 1 ? (W - m.l - m.r) / (rows.length - 1) : 0;
    rows.forEach((r, i) => {
      const on = shade(r);
      if (on && start === null) start = i;
      if ((!on || i === rows.length - 1) && start !== null) {
        const end = on ? i : i - 1;
        const x0 = Math.max(m.l, x(start) - step / 2), x1 = Math.min(W - m.r, x(end) + step / 2);
        shades += `<rect class="ext-shade" x="${x0}" y="${m.t}" width="${Math.max(0, x1 - x0)}" height="${H - m.t - m.b}"/>`;
        start = null;
      }
    });
  }
  const seps = separators.map((i) => `<line class="day-sep" x1="${x(i)}" x2="${x(i)}" y1="${m.t}" y2="${H - m.b}"/>`).join("");
  const hl = hlines.filter((h) => h.value != null).map((h) => `
    <line x1="${m.l}" x2="${W - m.r}" y1="${y(h.value)}" y2="${y(h.value)}" stroke="${h.color}" stroke-dasharray="4 4" stroke-width="1"/>
    <text class="hline-label" x="${W - m.r - 4}" y="${y(h.value) - 4}" text-anchor="end" fill="${h.color}">${esc(h.label)} ${fmt(h.value, 2)}</text>`).join("");
  const paths = series.map((s) => {
    let d = "", pen = false;
    rows.forEach((r, i) => {
      const v = r[s.key];
      if (v === null || v === undefined) { pen = false; return; }
      d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`; pen = true;
    });
    return `<path d="${d}" fill="none" stroke="${s.color}" stroke-width="${s.width || 2}" stroke-linejoin="round" stroke-linecap="round"/>`;
  }).join("");
  const zero = zeroLine ? `<line x1="${m.l}" x2="${W - m.r}" y1="${y(0)}" y2="${y(0)}" stroke="#666" stroke-dasharray="3 3"/>` : "";
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(series.map((s) => s.label).join(", "))} chart">
    ${shades}<g class="grid axis">${grid.join("")}${xl}</g>${seps}${zero}${hl}${paths}
    <line class="xhair" y1="${m.t}" y2="${H - m.b}" stroke="#777" stroke-width="1" visibility="hidden"/>
    <g class="dots"></g>
    <rect class="hit" x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}" fill="transparent"/></svg>`;
  const svg = el.querySelector("svg"), xh = svg.querySelector(".xhair"), dots = svg.querySelector(".dots");
  const hit = svg.querySelector("rect.hit");
  hit.addEventListener("mousemove", (ev) => {
    const box = svg.getBoundingClientRect();
    const px = ((ev.clientX - box.left) / box.width) * W;
    const i = Math.max(0, Math.min(rows.length - 1, Math.round(((px - m.l) / (W - m.l - m.r)) * (rows.length - 1))));
    const r = rows[i];
    xh.setAttribute("x1", x(i)); xh.setAttribute("x2", x(i)); xh.setAttribute("visibility", "visible");
    dots.innerHTML = series.filter((s) => r[s.key] != null).map((s) =>
      `<circle cx="${x(i)}" cy="${y(r[s.key])}" r="4" fill="${s.color}" stroke="#191919" stroke-width="2"/>`).join("");
    showTip(`<strong>${esc(tipTitle(r))}</strong>` + series.map((s) =>
      `<div class="row"><span><i style="display:inline-block;width:10px;height:2px;background:${s.color};vertical-align:middle;margin-right:6px"></i>${esc(s.label)}</span><span>${r[s.key] == null ? "–" : valueFmt(r[s.key])}</span></div>`).join(""),
      ev.clientX, ev.clientY);
  });
  hit.addEventListener("mouseleave", () => { xh.setAttribute("visibility", "hidden"); dots.innerHTML = ""; hideTip(); });
}

/* ---------------- SPY tab ---------------- */
/* The latest SPY price. During the session it's the live price; before the open and after the close
   the daily close is shown with the pre-market / after-hours price next to it. */
const chg = (v) => `<span class="${v >= 0 ? "bull-text" : "bear-text"}">${v >= 0 ? "+" : ""}${fmt(v, 2)}%</span>`;
function extendedQuote(t) {
  const q = t.quote;
  if (!q?.price || q.session === "regular") return "";
  const name = q.session === "pre-market" ? "Pre-market" : q.session === "after-hours" ? "After-hours" : "Last trade";
  return `${name} <strong>${fmt(q.price, 2)}</strong>${q.change_pct != null ? ` ${chg(q.change_pct)}` : ""} at ${esc(clock(q.time))}`;
}
function spyLiveHtml(t) {
  const q = t.quote, live = q?.session === "regular";
  const parts = [`<span class="px">${fmt(t.price, 2)}</span> ${chg(t.change_pct)}`,
    `<span class="muted small">${live ? `Market open · last trade ${esc(clock(q.time))}` : "Last close"}</span>`];
  const ext = extendedQuote(t);
  if (ext) parts.push(`<span class="ext small">${ext}</span>`);
  parts.push(`<span class="muted small">${t.data_source === "demo" ? "sample data" : q?.fetched_at ? `· prices fetched ${esc(clock(q.fetched_at))}` : ""}</span>`);
  return parts.join("");
}

/* ---------------- SPY price chart: candles, indicators, key levels ----------------
   Ranges: 1 Day (5-minute candles, extended hours), 1 Week (15-minute, last 5 sessions) and
   120 Sessions (daily). What's drawn follows the chart gear menu (settingsData.chart). */
let chartSpan = localStorage.getItem("spyChartSpan") || "120";
const intraCache = {};
const CHART_DEFAULTS = { type: "candles", volume: true, sma20: true, sma50: true, sma200: true, ema9: false, ema21: false,
  bbands: false, vwap: true, support_resistance: true, session_hl: true, prior_day_hl: true, premarket_hl: false,
  prev_close: true, ext_shading: true };
const chartPrefs = () => ({ ...CHART_DEFAULTS, ...(settingsData?.chart || {}) });

// Every toggle in the chart gear menu: key, label, colour (for the swatch and the line), and where it applies.
const CHART_ITEMS = [
  { group: "Moving averages & bands", items: [
    { key: "sma20", label: "SMA 20", color: "#338ced" },
    { key: "sma50", label: "SMA 50", color: "#e76624" },
    { key: "sma200", label: "SMA 200", color: "#9887ef" },
    { key: "ema9", label: "EMA 9", color: "#22d3ee" },
    { key: "ema21", label: "EMA 21", color: "#f472b6" },
    { key: "bbands", label: "Bollinger Bands (20, 2)", color: "#94a3b8" },
    { key: "vwap", label: "VWAP", color: "#facc15", only: "intraday" },
  ] },
  { group: "Levels", items: [
    { key: "support_resistance", label: "Support & resistance", color: "#16b84a", note: "From swing highs/lows on the daily chart" },
    { key: "session_hl", label: "Session high / low", color: "#e5e5e5" },
    { key: "prior_day_hl", label: "Prior day high / low", color: "#c084fc" },
    { key: "premarket_hl", label: "Pre-market high / low", color: "#60a5fa", only: "1d" },
    { key: "prev_close", label: "Previous close", color: "#a3a3a3" },
  ] },
  { group: "Display", items: [
    { key: "volume", label: "Volume bars", color: "#777" },
    { key: "ext_shading", label: "Shade pre-market / after-hours", color: "#555", only: "1d" },
  ] },
];
const ITEM = Object.fromEntries(CHART_ITEMS.flatMap((g) => g.items).map((it) => [it.key, it]));
const applies = (it, span) => !it.only || (it.only === "intraday" ? span !== "120" : it.only === span);

function chartLegend(overlays, band, levels, span) {
  const p = chartPrefs();
  const chips = [];
  for (const o of overlays) chips.push([o.key, o.label, o.color, false]);
  if (band) chips.push(["bbands", "Bollinger", ITEM.bbands.color, false]);
  const seen = new Set();
  for (const lv of levels) if (!seen.has(lv.key)) { seen.add(lv.key); chips.push([lv.key, ITEM[lv.key].label, lv.color, true]); }
  if (p.volume) chips.push(["volume", "Volume", "#777", false]);
  $("priceLegend").innerHTML = chips.map(([key, label, color, dashed]) =>
    `<span class="leg" data-legend="${esc(key)}" title="Click to hide – or use the chart gear for more">
      <i style="${dashed ? `background:none;border-top:1px dashed ${color};height:0` : `background:${color}`}"></i>${esc(label)}</span>`).join("")
    || "<span class='muted'>No indicators on – use the chart gear to add some.</span>";
}

function keyLevels(span, d) {
  // Horizontal lines for the current range, from the daily analysis (support/resistance, prior day)
  // and the intraday data (session and pre-market high/low).
  const p = chartPrefs(), t = state.dash?.technicals, L = t?.levels || {}, iv = d?.levels || {};
  const out = [];
  const add = (key, value, label, dash) => { if (p[key] && value != null) out.push({ key, value, label, color: ITEM[key].color, dash }); };
  if (p.support_resistance) {
    (L.resistances || []).slice(0, 3).forEach((r) => out.push({ key: "support_resistance", value: r.price, label: `R (${r.touches}×)`, color: "#eb6263", dash: "6 4" }));
    (L.supports || []).slice(0, 3).forEach((s) => out.push({ key: "support_resistance", value: s.price, label: `S (${s.touches}×)`, color: "#16b84a", dash: "6 4" }));
  }
  if (span === "120") {
    add("session_hl", L.session_high, "Session H", "2 3"); add("session_hl", L.session_low, "Session L", "2 3");
    add("prior_day_hl", L.prior_day_high, "Prior H", "8 3 2 3"); add("prior_day_hl", L.prior_day_low, "Prior L", "8 3 2 3");
    const h = t?.history || [];
    add("prev_close", h.length > 1 ? h[h.length - 2].c : null, "Prev close", "4 4");
  } else {
    add("session_hl", iv.session_high, "Session H", "2 3"); add("session_hl", iv.session_low, "Session L", "2 3");
    add("prior_day_hl", iv.prior_day_high, "Prior H", "8 3 2 3"); add("prior_day_hl", iv.prior_day_low, "Prior L", "8 3 2 3");
    if (span === "1d") { add("premarket_hl", iv.premarket_high, "PM H", "1 3"); add("premarket_hl", iv.premarket_low, "PM L", "1 3"); }
    add("prev_close", iv.prior_day_close ?? d?.prev_close, "Prev close", "4 4");
  }
  return out;
}

function chartOverlays(span) {
  const p = chartPrefs();
  return ["sma20", "sma50", "sma200", "ema9", "ema21", "vwap"]
    .filter((k) => p[k] && applies(ITEM[k], span))
    .map((k) => ({ key: k, label: ITEM[k].label, color: ITEM[k].color, width: k === "vwap" ? 1.6 : 1.3 }));
}

async function renderPriceChart(refetch) {
  document.querySelectorAll("#chartSpan button").forEach((b) => {
    b.classList.toggle("active", b.dataset.span === chartSpan);
    b.setAttribute("aria-selected", b.dataset.span === chartSpan);
  });
  const p = chartPrefs(), span = chartSpan, t = state.dash?.technicals;
  let rows, d = null, xTicks, separators = [], shade = null, tipTitle;
  if (span === "120") {
    if (!t) return;
    rows = t.history;
    $("chartTitle").textContent = "SPY daily – last 120 sessions";
    xTicks = (rs) => rs.map((r, i) => ({ i, r })).filter(({ r, i }) => i > 0 && r.date.slice(5, 7) !== rs[i - 1].date.slice(5, 7))
      .map(({ i, r }) => ({ i, text: new Date(r.date + "T12:00:00").toLocaleDateString("en-US", { month: "short" }) }));
    tipTitle = (r) => new Date(r.date + "T12:00:00").toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", year: "numeric" });
  } else {
    d = intraCache[span];
    if (!d || refetch) {
      if (!d) $("priceChart").innerHTML = "<div class='muted small' style='padding:40px 0'>Loading…</div>";
      try { d = intraCache[span] = await api(`/api/spy/intraday?span=${span}`); }
      catch (e) { $("priceChart").innerHTML = `<div class='muted small'>Could not load the intraday chart: ${esc(e.message)}</div>`; return; }
    }
    if (span !== chartSpan) return;  // the user switched while this loaded
    rows = d.rows || [];
    const zone = rows.length ? tzAbbr(rows[rows.length - 1].t) : tzAbbr();
    $("chartTitle").textContent = `${span === "1d" ? `SPY intraday · ${d.title || ""}` : `SPY last 5 sessions · ${d.title || ""}`} · ${d.interval || ""} candles · times in ${zone}`;
    if (!rows.length) {
      $("priceLegend").innerHTML = "";
      $("priceChart").innerHTML = "<div class='muted small' style='padding:40px 0'>No intraday data available right now. It comes from Yahoo Finance 1-minute bars; try a Quick update.</div>";
      return;
    }
    if (span === "1d") {
      const step = $("priceChart").clientWidth < 700 ? 4 : 2;
      const off = tzOffsetMs(Date.parse(rows[0].t), prefs.timezone);
      xTicks = (rs) => rs.map((r, i) => ({ i, r, min: Math.floor((Date.parse(r.t) + off) / 60000) % 1440 }))
        .filter(({ min }) => min % 60 === 0 && (min / 60) % step === 0)
        .map(({ i, r }) => ({ i, text: prefs.clock === "12h" ? fmtTime(r.t).replace(":00", "") : fmtTime(r.t) }));
      if (p.ext_shading) shade = (r) => r.ext;
      tipTitle = (r) => `${fmtTime(r.t, true)}${r.ext ? " · extended hours" : ""}`;
    } else {
      rows.forEach((r, i) => { if (i && r.day !== rows[i - 1].day) separators.push(i); });
      // VWAP restarts each day: break its line at day boundaries.
      const breaks = new Set(separators.map((i) => i - 1));
      rows = rows.map((r, i) => (breaks.has(i) ? { ...r, vwap: null } : r));
      xTicks = (rs) => [0, ...separators].map((i, k, a) => ({ i: Math.round((i + (a[k + 1] ?? rs.length) - 1) / 2), text: rs[i].day }));
      tipTitle = (r) => `${r.day} ${fmtTime(r.t, true)}`;
    }
  }
  const overlays = chartOverlays(span);
  const band = p.bbands ? { upper: "bb_upper", lower: "bb_lower", color: ITEM.bbands.color } : null;
  const levels = keyLevels(span, d);
  chartLegend(overlays, band, levels, span);
  candleChart($("priceChart"), rows, { type: p.type, overlays, band, levels, volume: p.volume, shade, separators, xTicks, tipTitle });
}

/* Chart gear: a bubble with on/off switches for every indicator, saved with the other settings. */
function chartSettingsHtml() {
  const p = chartPrefs(), span = chartSpan;
  const where = { "1d": "the 1 Day chart", intraday: "the 1 Day and 1 Week charts" };
  return `
    <div class="meta"><span>Saved · applies to all three chart ranges</span></div>
    <h3 id="modalTitle">Chart settings</h3>
    <div class="set-group"><h4>Chart</h4>
      <label class="set-row"><span>Chart type</span>
        <select data-chart="type"><option value="candles" ${p.type === "candles" ? "selected" : ""}>Candlesticks</option>
          <option value="line" ${p.type === "line" ? "selected" : ""}>Line</option></select></label>
    </div>
    ${CHART_ITEMS.map((g) => `<div class="set-group"><h4>${esc(g.group)}</h4>${g.items.map((it) => `
      <label class="set-row ${applies(it, span) ? "" : "dim"}"><span><span class="lbl"><i class="swatch" style="background:${it.color}"></i>${esc(it.label)}</span>
        ${it.note || it.only ? `<small>${esc([it.note, it.only ? `Shown on ${where[it.only]}` : ""].filter(Boolean).join(" · "))}</small>` : ""}</span>
        <input type="checkbox" data-chart="${esc(it.key)}" ${p[it.key] ? "checked" : ""}></label>`).join("")}</div>`).join("")}
    <div class="set-status muted small" id="chartSetStatus" aria-live="polite">Changes save automatically. Tip: click a legend item to hide it.</div>`;
}

async function saveChartSetting(key, value, statusEl) {
  const before = settingsData?.chart ? { ...settingsData.chart } : null;
  if (settingsData) settingsData.chart = { ...chartPrefs(), [key]: value };  // redraw right away
  renderPriceChart(false);
  try {
    settingsData = await api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ chart: { [key]: value } }) });
    if (statusEl) { statusEl.textContent = "Saved ✓"; statusEl.className = "set-status bull-text small"; }
  } catch (e) {
    if (settingsData && before) settingsData.chart = before;
    renderPriceChart(false);
    if (statusEl) { statusEl.textContent = `Couldn't save: ${e.message}`; statusEl.className = "set-status bear-text small"; }
    else showError(`Couldn't save chart setting: ${e.message}`);
  }
}

$("chartSettingsBtn").onclick = () => { $("modalBody").innerHTML = chartSettingsHtml(); showModal($("chartSettingsBtn")); };
$("modalBody").addEventListener("change", (ev) => {
  const el = ev.target.closest("[data-chart]");
  if (!el) return;
  saveChartSetting(el.dataset.chart, el.type === "checkbox" ? el.checked : el.value, $("chartSetStatus"));
});
$("priceLegend").addEventListener("click", (ev) => {
  const el = ev.target.closest("[data-legend]");
  if (el) saveChartSetting(el.dataset.legend, false, null);
});

document.querySelectorAll("#chartSpan button").forEach((b) => b.addEventListener("click", () => {
  chartSpan = b.dataset.span;
  localStorage.setItem("spyChartSpan", chartSpan);
  renderPriceChart(!intraCache[chartSpan]);
  if (state.dash) renderTechPanel(state.dash.technicals);
}));

/* The technical breakdown follows the chart: 1 Day scores the 5-minute bars, 1 Week the 15-minute bars,
   120 Sessions the daily bars (the one the overall day score and the learning use). */
const FRAME_INFO = {
  "mix": { name: "Learned mix", bars: "all three charts" },
  "1d": { name: "1 Day", bars: "5-minute bars", prior: "Prior-day", ext: "Session" },
  "5d": { name: "1 Week", bars: "15-minute bars", prior: "Prior-week", ext: "5-day" },
  "120": { name: "120 Sessions", bars: "daily bars", prior: "Prior-day", ext: "52-week" },
};
const TRADE_STYLE_NAMES = { "0dte": "0DTE", "1-2dte": "1–2 DTE", "weekly": "weekly (3–7 DTE)" };
const frameOf = (t, span) => (span === "120" ? t : t.frames?.[span] || null);

function techNoteHtml(t, f, span, saved) {  // when this breakdown was worked out, and what Score History keeps
  const parts = [];
  if (span === "120") {
    if (t.computed_at) parts.push(`Live · updated ${esc(fmtTime(t.computed_at))}${t.provisional ? ` using the pre-market price ${fmt(t.provisional.price, 2)} (as of ${esc(fmtTime(t.provisional.time))}) as today's bar` : ""}. This is the score the overall day score and the learning use.`);
  } else {
    parts.push(`Live · scored on the ${FRAME_INFO[span].name} chart's ${FRAME_INFO[span].bars}, latest bar ${esc(fmtTime(f.as_of))}. Plain weights – the learned weights come from the daily score.`);
  }
  const savedScore = saved && (span === "120" ? saved.tech_score : saved.frames?.[span]);
  if (saved && savedScore != null) {
    const day = dayIn(MARKET_TZ, saved.scanned_at) === saved.target_date ? "today's first scan" : "the latest scan";
    parts.push(`Score History saved ${signed(savedScore)} for this chart from ${day} at ${esc(fmtTime(saved.scanned_at))}${saved.first_of_day ? " – quick updates and later scans don't change it" : " – the first scan on the day will replace it"}.`);
  }
  return parts.join(" ");
}

function renderTechPanel(t) {
  const span = chartSpan, info = FRAME_INFO[span], f = frameOf(t, span);
  $("techTitle").textContent = `Technical score breakdown · ${info.name}`;
  $("framePick").innerHTML = ["1d", "5d", "120"].map((s) => {
    const x = frameOf(t, s);
    return `<button type="button" class="frame-chip${s === span ? " active" : ""}" data-frame="${s}" title="Show the ${FRAME_INFO[s].name} chart and its breakdown">
      ${FRAME_INFO[s].name} <strong class="${x ? tone(x.score) : "muted"}-text">${x ? signed(x.score) : "–"}</strong></button>`;
  }).join("");
  ["signalsTitle", "levelsTitle", "indicatorsTitle"].forEach((id) => {
    $(id).textContent = `${{ signalsTitle: "Signals", levelsTitle: "Key levels", indicatorsTitle: "Indicators" }[id]} · ${info.name}`;
  });
  if (!f) {
    setScore($("techScore2"), 0); $("techScore2").textContent = "–";
    $("trendText").textContent = "";
    $("techNote").textContent = `Not enough ${info.bars} yet to score this chart – it fills in once SPY's intraday data has downloaded.`;
    ["components", "signals", "levels", "indicators"].forEach((id) => { $(id).innerHTML = ""; });
    return;
  }
  setScore($("techScore2"), f.score);
  const learnedNote = span === "120" && t.score_raw != null && Math.round(t.score_raw) !== Math.round(t.score)
    ? ` · ${signed(t.score_raw)} before learned weights` : "";
  $("trendText").textContent = `${f.label} · ${f.trend}${learnedNote}`;
  $("techNote").innerHTML = techNoteHtml(t, f, span, state.dash?.saved_prediction);
  const on = span === "120" ? "" : ` on the ${info.name} chart`;
  $("components").innerHTML = f.components.map((c) => `
    <div class="comp"><div class="comp-head"><span>${esc(c.name)} <span class="muted small">(${Math.round(c.weight * 100)}%)</span>
      ${span === "120" && c.learned != null && Math.abs(c.learned - 1) >= 0.02 ? `<span class="learned-chip" title="Learned from the score history: this part's ${c.score > 0 ? "bullish" : "bearish"} readings count ×${fmt(c.learned, 2)}">learned ×${fmt(c.learned, 2)}</span>` : ""}</span>
      <strong class="${tone(c.score)}-text">${signed(c.score)}</strong></div>
      <div class="div-bar"><div class="mid"></div><div class="fill ${c.score >= 0 ? "pos" : "neg"}" style="width:${Math.abs(c.score) / 2}%"></div></div>
      <div class="comp-detail">${esc(c.detail)}</div>
      <div class="comp-actions">
        ${c.reasons?.length ? `<details class="comp-why"><summary>How it got ${signed(c.score)}</summary><ul>${c.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul></details>` : ""}
        <button type="button" class="ask-btn" data-ask="${esc(`Why is ${c.name} at ${signed(c.score)}${on}?`)}" title="Ask the AI to explain this score">Ask AI why</button>
      </div></div>`).join("");

  $("signals").innerHTML = f.signals.map((s) =>
    `<li class="${esc(s.tone)}"><span class="tag ${s.tone === "bullish" ? "bull-text" : s.tone === "bearish" ? "bear-text" : "muted"}">${esc(s.tone)}</span>${esc(s.text)}</li>`).join("")
    || "<li class='muted'>No notable signals on this chart.</li>";

  const L = f.levels, fp = L.floor_pivots;
  const rows = [
    ...L.resistances.slice(0, 3).reverse().map((r) => [`Resistance (${r.touches}×)`, r.price]),
    ["Price", f.price],
    ...L.supports.slice(0, 3).map((s) => [`Support (${s.touches}×)`, s.price]),
    [`${info.prior} high / low`, `${fmt(L.prior_day_high, 2)} / ${fmt(L.prior_day_low, 2)}`],
    ["Pivot · R1 · S1", `${fmt(fp.pivot, 2)} · ${fmt(fp.r1, 2)} · ${fmt(fp.s1, 2)}`],
    [`${info.ext} high / low`, `${fmt(L.high_52w, 2)} / ${fmt(L.low_52w, 2)}`],
  ];
  $("levels").innerHTML = rows.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${typeof v === "number" ? fmt(v, 2) : esc(v)}</td></tr>`).join("");
  const I = f.indicators;
  const per = span === "120" ? "" : ` <span class="muted small">(${esc(info.bars)})</span>`;
  const ind = [["RSI (14)", fmt(I.rsi14)], ["MACD / signal", `${fmt(I.macd, 2)} / ${fmt(I.macd_signal, 2)}`],
    ["MACD histogram", fmt(I.macd_hist, 3)], ["EMA 9 / 21", `${fmt(I.ema9, 2)} / ${fmt(I.ema21, 2)}`],
    ["SMA 20 / 50 / 200", `${fmt(I.sma20, 2)} / ${fmt(I.sma50, 2)} / ${fmt(I.sma200, 2)}`],
    ["ATR (14)", fmt(I.atr14, 2)], ["VIX", I.vix == null ? "–" : `${fmt(I.vix, 2)} (${I.vix_change_pct >= 0 ? "+" : ""}${fmt(I.vix_change_pct)}%)`]];
  if (t.expected_move) ind.push(["Expected move (1 day)", `±${fmt(t.expected_move.daily, 2)}`]);
  $("indicators").innerHTML = ind.map(([k, v], i) => `<tr><td>${esc(k)}${i < 6 ? per : ""}</td><td>${esc(v)}</td></tr>`).join("");
}
$("framePick").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-frame]");
  if (b) document.querySelector(`#chartSpan button[data-span="${b.dataset.frame}"]`)?.click();
});

function renderSpy(t) {
  $("spyLive").innerHTML = spyLiveHtml(t);
  $("dataSource").textContent = t.data_source === "demo" ? "(sample data – live download unavailable)" : "";
  renderPriceChart(true);

  renderTechPanel(t);
}

/* ---------------- calendar ---------------- */
async function loadCalendar() {
  try {
    state.cal = await api("/api/calendar?days=120");
    if (!state.calMonth) { const n = new Date(); state.calMonth = new Date(n.getFullYear(), n.getMonth(), 1); }
    renderCalendar();
  } catch (e) { showError(`Could not load calendar: ${e.message}`); }
}

function renderCalendar() {
  const c = state.cal, first = state.calMonth;
  $("calMonth").textContent = first.toLocaleDateString(undefined, { month: "long", year: "numeric" });
  $("calUpdated").textContent = c.demo_mode ? "Sample events (demo mode)"
    : c.refresh.earnings_running ? "Reading the earnings dates of SPY's top 50 companies (about a minute)…"
    : c.refresh.running ? "Fetching economic releases…"
    : c.updated_at ? `Earnings & economic releases updated ${fmtDateTime(c.updated_at)}` : "Earnings & economic releases not fetched yet – click Refresh";
  const cov = c.coverage || {};
  $("calCoverage").className = `cal-coverage small ${cov.problems?.length && !c.demo_mode ? "stale" : "muted"}`;
  $("calCoverage").textContent = c.demo_mode ? "" : cov.problems?.length
    ? `Out of date: ${cov.problems.join("; ")}. The full scan scores inflation, Fed, economic data and earnings news as usual until it's current – click Refresh calendar.`
    : `Economic releases known through ${shortDate(cov.econ_through)} (the free feed only lists the current week; next week's releases appear on Sunday). Earnings of SPY's top 50 companies (date, before the open or after the close, EPS estimate) checked ${cov.earnings_checked_at ? fmtDateTime(cov.earnings_checked_at) : "–"}; re-checked about once a day.`;
  $("calRefresh").disabled = c.demo_mode || c.refresh.running;
  if (c.refresh.error) showError(`Calendar refresh failed: ${c.refresh.error}`);

  const byDate = {};
  c.events.forEach((e) => (byDate[e.date] = byDate[e.date] || []).push(e));
  const todayIso = dayIn(prefs.timezone);
  const start = new Date(first); start.setDate(1 - first.getDay());
  let html = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map((d) => `<div class="cal-dow">${d}</div>`).join("");
  for (let i = 0; i < 42; i++) {
    const d = new Date(start); d.setDate(start.getDate() + i);
    const iso = isoLocal(d), evs = byDate[iso] || [];
    const closed = d.getDay() === 0 || d.getDay() === 6 || evs.some((e) => e.category === "holiday" && /closed/i.test(e.title));
    const shown = evs.length > 4 ? evs.slice(0, 3) : evs;
    html += `<div class="cal-cell ${d.getMonth() !== first.getMonth() ? "other" : ""} ${iso === todayIso ? "today" : ""} ${closed ? "closed" : ""}" data-date="${iso}" title="Click for this day's events">
      <div class="cal-day">${d.getDate()}</div>
      ${shown.map((e) => `<div class="cal-ev ${e.category === "holiday" ? "holiday" : esc(e.importance)}" ${evAttr(e)} title="${esc(`${e.time_et ? evTime(e) + " – " : ""}${evText(e, e.title)}${e.result ? ` – ${resultLine(e)}` : ""} (click for details)`)}">${esc(evText(e, e.title))}${e.result ? ` <b>${esc(e.result.actual)}</b>` : ""}</div>`).join("")}
      ${evs.length > shown.length ? `<div class="cal-more">+${evs.length - shown.length} more</div>` : ""}
    </div>`;
  }
  $("calGrid").innerHTML = html;

  const monthEvents = c.events.filter((e) => e.date.startsWith(iso(first).slice(0, 7)));
  $("calList").innerHTML = `<tr><th>Date</th><th>Time (ET)</th><th>Event</th><th>Impact</th><th>Result / notes</th></tr>` +
    (monthEvents.map((e) => `<tr class="clickable" ${evAttr(e)}><td>${esc(shortDate(e.date))}</td><td>${esc(evTime(e))}</td><td>${esc(evText(e, e.title))}</td>
      <td><span class="imp ${esc(e.importance)}">${esc(e.importance)}</span></td><td>${e.result ? `${resultChip(e)} <span class="small">${esc(resultLine(e))}</span>` : `<span class="muted">${esc(e.notes || "")}</span>`}</td></tr>`).join("")
     || `<tr><td colspan="5" class="muted">No events this month.</td></tr>`);
}
const pad2 = (n) => String(n).padStart(2, "0");
const isoLocal = (d) => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
const iso = isoLocal;
$("calPrev").onclick = () => { state.calMonth = new Date(state.calMonth.getFullYear(), state.calMonth.getMonth() - 1, 1); renderCalendar(); };
$("calNext").onclick = () => { state.calMonth = new Date(state.calMonth.getFullYear(), state.calMonth.getMonth() + 1, 1); renderCalendar(); };
$("calRefresh").onclick = async () => {
  try {
    await api("/api/calendar/refresh", { method: "POST" });
    $("calRefresh").disabled = true;
    const poll = setInterval(async () => {
      await loadCalendar();
      if (!state.cal.refresh.running) { clearInterval(poll); loadDashboard(); }
    }, 4000);
  } catch (e) { showError(e.message); }
};

/* ---------------- event details panel ---------------- */
const evRegistry = new Map();
function evAttr(e) {
  const key = `${e.date}|${e.title}`;
  evRegistry.set(key, e);
  return `data-ev="${esc(key)}" tabindex="0" role="button"`;
}
const IMPORTANCE_TEXT = { high: "High impact", medium: "Medium impact", low: "Low impact" };

function relatedNews(e) {
  const cats = state.dash?.brief?.categories || [];
  const cat = cats.find((c) => c.key === e.news_category);
  if (!cat) return "";
  const terms = (e.match_terms || []).map((t) => t.toLowerCase());
  let items = (cat.sources || []).filter((s) => terms.some((t) => s.title.toLowerCase().includes(t)));
  const specific = items.length > 0;
  if (!specific && e.category !== "earnings") items = (cat.sources || []).slice(0, 4);
  const scanned = state.dash.brief.demo ? "sample data" : `scan of ${new Date(state.dash.brief.generated_at).toLocaleDateString()}`;
  return `<h4>From your latest scan (${esc(scanned)})</h4>
    <div>${esc(cat.name)}: <strong class="${tone(cat.score)}-text">${signed(cat.score)}</strong> – ${esc(cat.headline)}</div>
    ${items.length ? `<ul class="related">${items.slice(0, 5).map((s) =>
      `<li><a href="${safeUrl(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.title)}</a></li>`).join("")}</ul>`
      : `<div class="muted small">No headlines about this in the latest scan.</div>`}
    ${!specific && items.length ? `<div class="muted small">General ${esc(cat.name.toLowerCase())} headlines – none mention this event directly.</div>` : ""}`;
}

function openEvent(e, anchor) {
  const numbers = e.notes ? `<div class="numbers">${esc(evText(e, e.notes))}</div>` : "";
  $("modalBody").innerHTML = `
    <div class="meta"><span class="imp ${esc(e.importance)}">${esc(IMPORTANCE_TEXT[e.importance] || e.importance)}</span>
      <span>${esc(new Date(e.date + "T12:00:00").toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric", year: "numeric" }))}</span>
      ${e.time_et ? `<span>· ${esc(evTime(e))}</span>` : ""}</div>
    <h3 id="modalTitle">${esc(evText(e, e.title))}</h3>
    ${numbers}
    ${resultHtml(e)}
    <h4>What it is and why it matters for SPY</h4>
    <p>${esc(evText(e, e.about))}</p>
    ${relatedNews(e)}
    <h4>Links</h4>
    <div class="links">${(e.links || []).map((l) =>
      `<a href="${safeUrl(l.url)}" target="_blank" rel="noopener noreferrer">${esc(l.title)}</a>`).join("")}</div>`;
  showModal(anchor);
}

function openDay(isoDate, anchor) {
  const evs = (state.cal?.events || []).filter((e) => e.date === isoDate);
  const nice = new Date(isoDate + "T12:00:00").toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric", year: "numeric" });
  $("modalBody").innerHTML = `<h3 id="modalTitle">${esc(nice)}</h3>` + (evs.length
    ? `<ul class="day-list">${evs.map((e) => `<li ${evAttr(e)}><span class="imp ${esc(e.importance)}">${esc(e.importance)}</span>
        ${e.time_et ? `<span class="muted small">${esc(evTime(e))}</span> ` : ""}${esc(evText(e, e.title))}</li>`).join("")}</ul>
       <div class="muted small">Click an event for details and links.</div>`
    : `<p class="muted">No scheduled market events on this day.</p>`);
  showModal(anchor);
}

/* The popup is a speech bubble placed next to whatever was clicked, with an arrow pointing at it.
   It goes to the right of the item if there's room, else the left, else below or above.
   On narrow screens, or with nothing to point at, it's centered. */
let lastFocus = null, anchorEl = null;
function showModal(anchor) {
  const open = !$("modal").hidden;
  // Clicking inside the bubble (e.g. an event in a day's list) keeps it pointing at the original item.
  if (!(open && anchor && $("bubble").contains(anchor))) anchorEl = anchor || null;
  if (!open) lastFocus = document.activeElement;
  $("modal").hidden = false;
  $("bubble").scrollTop = 0;
  placeBubble();
  $("modalClose").focus({ preventScroll: true });
}
function closeModal() {
  $("modal").hidden = true;
  anchorEl = null;
  if (lastFocus) lastFocus.focus({ preventScroll: true });
}

function placeBubble() {
  const b = $("bubble"), arrow = $("bubbleArrow");
  const vw = window.innerWidth, vh = window.innerHeight, gap = 14, m = 8;
  b.classList.remove("centered");
  b.style.left = b.style.top = b.style.maxHeight = "";
  const r = anchorEl && anchorEl.isConnected ? anchorEl.getBoundingClientRect() : null;
  if (!r || vw < 640 || r.bottom < 0 || r.top > vh) {
    b.classList.add("centered"); arrow.hidden = true; return;
  }
  const w = b.offsetWidth;
  let h = b.offsetHeight;
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  let side, left, top;
  if (r.right + gap + w <= vw - m) { side = "left"; left = r.right + gap; }
  else if (r.left - gap - w >= m) { side = "right"; left = r.left - gap - w; }
  if (side) {
    top = clamp(r.top + r.height / 2 - h / 2, m, vh - h - m);
  } else {
    left = clamp(r.left + r.width / 2 - w / 2, m, vw - w - m);
    const below = vh - m - (r.bottom + gap), above = r.top - gap - m;
    if (h <= below) { side = "top"; top = r.bottom + gap; }
    else if (h <= above) { side = "bottom"; top = r.top - gap - h; }
    else if (Math.max(below, above) >= 200) {
      // Too tall for either side: use the roomier side and let the bubble scroll inside.
      h = Math.max(below, above);
      b.style.maxHeight = `${h}px`;
      if (below >= above) { side = "top"; top = r.bottom + gap; } else { side = "bottom"; top = m; }
    } else { b.classList.add("centered"); arrow.hidden = true; return; }
  }
  b.style.left = `${left}px`; b.style.top = `${top}px`;
  // arrow: a rotated square straddling the bubble edge that faces the item
  arrow.hidden = false;
  arrow.className = `bubble-arrow ${side}`;
  const half = 7;
  if (side === "left" || side === "right") {
    const y = clamp(r.top + r.height / 2, top + 16, top + h - 16);
    arrow.style.top = `${y - half}px`;
    arrow.style.left = `${side === "left" ? left - half : left + w - half}px`;
  } else {
    const x = clamp(r.left + r.width / 2, left + 16, left + w - 16);
    arrow.style.left = `${x - half}px`;
    arrow.style.top = `${side === "top" ? top - half : top + h - half}px`;
  }
}
window.addEventListener("resize", () => { if (!$("modal").hidden) placeBubble(); });
window.addEventListener("scroll", () => { if (!$("modal").hidden) placeBubble(); }, true);
$("modalClose").onclick = closeModal;
$("modal").addEventListener("click", (ev) => { if (ev.target === $("modal")) closeModal(); });
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && !$("modal").hidden) closeModal();
  if (ev.key === "Enter" && ev.target.dataset?.ev) openEvent(evRegistry.get(ev.target.dataset.ev), ev.target);
  if (ev.key === "Enter" && ev.target.dataset?.watch) openWatch(ev.target.dataset.watch, ev.target);
});
document.addEventListener("click", (ev) => {
  if (ev.target.closest("a")) return;
  const wEl = ev.target.closest("[data-watch]");
  if (wEl) { openWatch(wEl.dataset.watch, wEl); return; }
  const evEl = ev.target.closest("[data-ev]");
  if (evEl) { const e = evRegistry.get(evEl.dataset.ev); if (e) openEvent(e, evEl); return; }
  const cell = ev.target.closest(".cal-cell[data-date]");
  if (cell) openDay(cell.dataset.date, cell);
});

/* ---------------- score history & learning ---------------- */
async function loadHistory() {
  try {
    state.hist = await api("/api/history");
    renderHistoryTab(state.hist);
  } catch (e) { showError(`Could not load score history: ${e.message}`); }
}

const pct = (v) => (v == null ? "–" : `${Math.round(v)}%`);

const pctMove = (r) => `<span class="${r >= 0 ? "bull-text" : "bear-text"}">${r >= 0 ? "+" : ""}${fmt(r, 2)}%</span>`;
const previewSource = (v) => v.source === "pre-market" ? `pre-market ${fmtTime(v.as_of)}`
  : v.source === "closed" ? `at the close${gradeAt() ? ` – final grade at ${gradeAt()}` : ""}` : `as of ${fmtTime(v.as_of)}`;

/* How a prediction is graded depends on what was traded when it was made: 0DTE from that day's open to
   its close, 1–2 DTE from the previous close, weekly over 5 trading days. */
const horizonOf = (p) => p.outcome?.horizon || p.preview?.horizon || p.horizon || "1-2dte";
const horizonDays = (p) => (horizonOf(p) === "weekly" ? 5 : 1);
const startName = (p) => (horizonOf(p) === "0dte" ? "open" : "previous close");
const horizonText = (p) => ({ "0dte": "0DTE – graded on that day's open-to-close move",
  "1-2dte": "1–2 DTE – graded on the close-to-close move",
  "weekly": "weekly – graded on the move over 5 trading days" })[horizonOf(p)];
const gradeAt = () => (state.hist?.grade_at ? fmtTime(state.hist.grade_at) : null);
const gradeWhen = (p) => (horizonDays(p) > 1
  ? `at the final grade time after the 5th trading day's close${p.preview?.days_done != null ? ` (${p.preview.days_done} of 5 done)` : ""}`
  : gradeAt() && dayIn(MARKET_TZ, state.hist.grade_at) === p.target_date
    ? `automatically at ${gradeAt()} using the official close (Settings → Final grade)`
    : "at the final grade time after the close, using the official close (Settings → Final grade)");

function previewHtml(p, full) {  // the grade a waiting day would get if SPY closed at the latest price
  const v = p.preview;
  const days = horizonDays(p), em = (p.expected_move_pct || 1) * Math.sqrt(days);
  const head = `<p>SPY is at <strong>${fmt(v.price, 2)}</strong> (${pctMove(v.return_pct)} vs the ${fmt(v.prev_close, 2)} ${startName(p)}, ${esc(previewSource(v))}${days > 1 && v.days_done != null ? `, ${v.days_done} of 5 trading days` : ""}).
    If it ${days > 1 ? "ended the 5 days" : "closed"} there, the actual score would be <strong class="${tone(v.judged_score ?? v.actual_score)}-text">${signed(v.judged_score ?? v.actual_score)} ${esc(v.judged_label || v.actual_label)}</strong>${v.after_scan && Math.abs(v.after_scan.known_pct) >= 0.05 ? ` (the ${pct2(v.after_scan.return_pct)} after the scan)` : ""}
    against the predicted <strong class="${tone(p.overall)}-text">${signed(p.overall)}</strong>: error ${signed(v.error)} ·
    <span class="hit ${v.direction_hit ? "yes" : "no"}">${v.direction_hit ? "✓ right call" : "✗ wrong call"}</span>.</p>`;
  const rule = Math.abs(p.overall) < 20
    ? `The prediction was Neutral (${signed(p.overall)}), so it counts as right if the actual score stays between −19 and +19 (a move of less than about ${fmt(0.5 * em, 2)}%).`
    : `The prediction was ${p.overall > 0 ? "bullish" : "bearish"}, so it counts as right if SPY ${days > 1 ? "ends the 5 trading days" : "closes"} ${p.overall > 0 ? "above" : "below"} the ${startName(p)} ${fmt(v.prev_close, 2)}.`;
  const learn = v.adjustments?.length
    ? `<ul>${v.adjustments.map((a) => `<li>${esc(a.text)}</li>`).join("")}</ul>` : `<p class="muted small">No meaningful weight changes – the prediction is close to the move so far.</p>`;
  return `${head}<p class="muted small">Graded as ${esc(horizonText(p))}. ${esc(rule)} One expected move (±${fmt(em, 2)}% ${days > 1 ? "over 5 days" : "for the day"}, from the VIX) = 40 points.</p>
    ${full ? `<h4>What the model would learn if it ${days > 1 ? "ended" : "closed"} here</h4>${learn}` : ""}
    <p class="muted small">Nothing is saved yet – the real grade and learning happen ${esc(gradeWhen(p))}.</p>`;
}

function renderLiveGrade(h) {
  const p = h.predictions.slice().reverse().find((x) => !x.outcome && x.preview);
  if (!p) { $("liveGrade").innerHTML = ""; return; }
  const wasOpen = $("liveGrade").querySelector("details")?.open;
  $("liveGrade").innerHTML = `<div class="card live-grade">
    <div class="card-title">${esc(shortDate(p.target_date))} so far – waiting for ${horizonDays(p) > 1 ? "the 5th trading day's close" : "the close"} <span class="live-tag">not final</span></div>
    ${previewHtml(p, false)}
    ${p.preview.adjustments?.length ? `<details class="comp-why"><summary>What the model would learn if it closed here (${p.preview.adjustments.length} change${p.preview.adjustments.length === 1 ? "" : "s"})</summary>
      <ul>${p.preview.adjustments.map((a) => `<li>${esc(a.text)}</li>`).join("")}</ul></details>` : ""}
  </div>`;
  if (wasOpen) $("liveGrade").querySelector("details").open = true;
}

/* Which inputs predict SPY: every news category, chart and chart part graded on its own against the
   move after the scan, with the weight the learning has given it so far. */
function learnedWeightText(h, key) {
  const m = h.model || {};
  const both = (x) => (x ? `×${fmt(x.neg, 2)} bearish · ×${fmt(x.pos, 2)} bullish` : "–");
  if (key.startsWith("cat:")) return both(m.multipliers?.[key.slice(4)]);
  if (key.startsWith("part:")) return both(m.tech_multipliers?.[key.slice(5)]);
  if (key.startsWith("chart:")) {
    const mix = m.chart_mixes?.[h.trade_style];
    const tot = mix ? Object.values(mix).reduce((a, b) => a + b, 0) : 0;
    return mix && tot ? `${Math.round((mix[key.slice(6)] || 0) / tot * 100)}% of the chart mix` : "–";
  }
  if (key === "news") return m.blend ? `${Math.round(m.blend.news * 100)}% of the day score` : "–";
  if (key === "tech") return m.blend ? `${Math.round(m.blend.technicals * 100)}% of the day score` : "–";
  return "–";
}
function renderInputs(h) {
  const rows = h.stats.inputs || [];
  const t = h.stats.timing || {};
  const part = (x, label) => (x?.count ? `${label}: ${pct(x.hit_rate)} right (${x.direction_hits}/${x.count})` : null);
  const su = h.stats.surprise || {};
  $("inputsTiming").textContent = [part(t.pre_open, "Predictions made before the open"), part(t.after_open, "made after the open"),
    su.days ? `${su.days} surprise day${su.days === 1 ? "" : "s"} (big news after the scan) left out of this table: ${pct(su.hit_rate)} right on those, ${pct(su.normal_hit_rate)} on the other ${su.normal_days}` : null,
    su.late_news_days ? `when news after the scan scored 20+ from zero, SPY went its way ${su.reaction_hits} of ${su.late_news_days} times` : null]
    .filter(Boolean).join(" · ");
  if (!rows.length) {
    $("inputsTable").innerHTML = `<tr><td class="muted small">No graded days yet.</td></tr>`;
    return;
  }
  const groups = { total: "Overall", news: "News categories", chart: "Charts", part: "120 Sessions chart parts" };
  let last = null;
  $("inputsTable").innerHTML = `<tr><th>Input</th><th>Calls</th><th>Right</th><th title="How closely the score tracks the move after the scan, −1 to +1">Correlation</th><th>Learned weight</th><th>Verdict</th></tr>`
    + rows.map((r) => {
      const head = r.group !== last ? `<tr class="grp"><td colspan="6">${esc(groups[r.group] || r.group)}</td></tr>` : "";
      last = r.group;
      const cls = r.verdict === "predictive" ? "predictive" : r.verdict === "misleading" ? "misleading" : "quiet";
      const avgs = [r.avg_when_bullish != null ? `when bullish SPY averaged ${signed(r.avg_when_bullish)}` : null,
        r.avg_when_bearish != null ? `when bearish ${signed(r.avg_when_bearish)}` : null].filter(Boolean).join(", ");
      const rel = r.release_sides ? `<div class="muted small" title="Days with a scheduled release in this category (CPI, FOMC, jobs, earnings…)">release days: ${pct(r.release_hit_rate)} (${r.release_hits}/${r.release_sides})</div>` : "";
      const quiet = r.quiet_days ? `<div class="muted small" title="Nothing scheduled and nothing new: no call made">+${r.quiet_days} quiet</div>` : "";
      return `${head}<tr title="${esc(avgs)}"><td>${esc(r.name.replace(" (120 Sessions)", ""))}</td>
        <td>${r.sides} <span class="muted small">of ${r.days} days</span>${quiet}</td>
        <td>${r.hit_rate == null ? "–" : `<strong>${pct(r.hit_rate)}</strong> <span class="muted small">${r.hits}/${r.sides}</span>`}${rel}</td>
        <td class="${r.corr > 0.05 ? "bull" : r.corr < -0.05 ? "bear" : "muted"}-text">${r.corr == null ? "–" : (r.corr > 0 ? "+" : "") + fmt(r.corr, 2)}</td>
        <td class="muted small">${esc(learnedWeightText(h, r.key))}</td>
        <td><span class="verdict-chip ${cls}">${esc(r.verdict)}</span></td></tr>`;
    }).join("");
}

// The day's close forecast (forecast.py): direction, % change from the previous close, the closing price.
const ARROW = { up: "▲", down: "▼", flat: "■" };
const pct2 = (x) => `${x >= 0 ? "+" : ""}${fmt(x, 2)}%`;
function fcCell(p) {
  const f = p.forecast;
  if (!f) return `<td><span class="muted small" title="Saved before forecasts were added, or the scan couldn't make one">–</span></td>`;
  const r = f.result;
  const tip = r ? `Forecast ${pct2(f.change_pct)} → ${fmt(f.close, 2)} (range ${fmt(f.range[0], 2)}–${fmt(f.range[1], 2)}). Closed ${fmt(r.close, 2)} (${pct2(r.actual_pct)}): direction ${r.direction_hit ? "right" : "wrong"}, missed by ${pct2(r.miss_pct)}, ${r.in_range ? "inside" : "outside"} the range.`
    : `Forecast ${pct2(f.change_pct)} → ${fmt(f.close, 2)}, likely ${fmt(f.range[0], 2)}–${fmt(f.range[1], 2)} – graded at the close`;
  const cls = f.direction === "up" ? "bull" : f.direction === "down" ? "bear" : "muted";
  return `<td title="${esc(tip)}"><span class="${cls}-text"><strong>${ARROW[f.direction]} ${pct2(f.change_pct)}</strong></span>
    <span class="muted small">→ ${fmt(f.close, 2)}</span>${r ? ` <span class="hit ${r.direction_hit ? "yes" : "no"}">${r.direction_hit ? "✓" : "✗"}</span>` : ""}</td>`;
}
function forecastHtml(p) {  // the pop-up's forecast section
  const f = p.forecast;
  if (!f) return "";
  const r = f.result;
  return `<h4>Close forecast</h4>
    <div class="numbers"><span class="${f.direction === "up" ? "bull" : f.direction === "down" ? "bear" : "muted"}-text"><strong>${ARROW[f.direction]} ${esc(f.direction)} ${pct2(f.change_pct)}</strong></span>
      → close <strong>${fmt(f.close, 2)}</strong> · likely ${fmt(f.range[0], 2)} – ${fmt(f.range[1], 2)}${f.prob_up != null ? ` · ${f.prob_up}% chance of closing up` : ""} · confidence ${esc(f.confidence || "–")}</div>
    <p class="muted small">Made ${esc(fmtTime(f.made_at))} with SPY at ${fmt(f.spy_at_forecast, 2)} (previous close ${fmt(f.prev_close, 2)}).
      AI forecast ${f.ai_pct != null ? pct2(f.ai_pct) : "unavailable"} · formula from the day score ${signed(f.day_score)}: ${pct2(f.formula_pct)} · blended ${Math.round(f.blend_ai * 100)}% AI.</p>
    ${f.reasoning ? `<p>${esc(f.reasoning)}</p>` : ""}
    ${f.drivers?.length ? `<div class="muted small">Drivers</div><ul>${f.drivers.map((d) => `<li>${esc(d)}</li>`).join("")}</ul>` : ""}
    ${f.risks?.length ? `<div class="muted small">What would make it wrong</div><ul>${f.risks.map((d) => `<li>${esc(d)}</li>`).join("")}</ul>` : ""}
    ${r ? `<p><strong>Result:</strong> closed ${fmt(r.close, 2)} (${pct2(r.actual_pct)}, ${esc(r.actual_direction)}) –
      <span class="hit ${r.direction_hit ? "yes" : "no"}">${r.direction_hit ? "✓ direction right" : "✗ direction wrong"}</span>,
      missed by ${pct2(r.miss_pct)} (${fmt(r.miss_em, 2)} expected moves), close ${r.in_range ? "inside" : "outside"} the range.
      ${r.ai_miss_pct != null ? `<span class="muted small">AI missed by ${pct2(r.ai_miss_pct)}, formula by ${pct2(r.formula_miss_pct)}.</span>` : ""}</p>
      ${f.learned_change ? `<p class="muted small">${esc(f.learned_change.text)}</p>` : ""}`
      : `<p class="muted small">Graded at the day's final grade, against the official close.</p>`}`;
}
function renderForecastCard(h) {
  const f = h.stats.forecast || {};
  const blend = (h.model.forecast_blend || {}).ai ?? 0.6;
  if (!f.count) {
    $("forecastCard").innerHTML = `<div class="card-title">Close forecast accuracy</div>
      <p class="muted small">The first full scan of each trading day predicts where SPY closes: direction, % change and a closing range. They're graded at the close and show up here. Blend now: ${Math.round(blend * 100)}% AI forecast, ${Math.round((1 - blend) * 100)}% from the day score.</p>`;
    return;
  }
  const tile = (t, v, sub) => `<div><div class="muted small">${esc(t)}</div><div class="tile-score">${v}</div><div class="muted small">${sub}</div></div>`;
  $("forecastCard").innerHTML = `<div class="card-title">Close forecast accuracy <span class="muted small">(${f.count} day${f.count === 1 ? "" : "s"})</span></div>
    <div class="forecast-tiles">
      ${tile("Direction right", pct(f.hit_rate), `last 20: ${pct(f.last20_hit_rate)} · "always up" would get ${pct(f.always_up_rate)}`)}
      ${tile("Average miss", `${fmt(f.avg_miss_pct, 2)}%`, `${fmt(f.avg_miss_em, 2)} expected moves · bias ${pct2(f.bias_pct)}`)}
      ${tile("Closed inside the range", pct(f.in_range_rate), "the forecast's likely closing range")}
      ${tile("Average miss: AI vs formula", f.ai_avg_miss_pct != null ? `<span class="tile-pair">AI ${fmt(f.ai_avg_miss_pct, 2)}% · formula ${fmt(f.formula_avg_miss_pct, 2)}%</span>` : "–", `blend now ${Math.round(blend * 100)}% AI – it moves toward whichever is closer`)}
    </div>`;
}

function renderHistoryTab(h) {
  renderLiveGrade(h);
  renderForecastCard(h);
  const st = h.stats, graded = h.predictions.filter((p) => p.outcome);
  $("histNote").textContent = h.demo
    ? "DEMO: a year (250 days) of simulated scans. The simulated market secretly reacts 1.7× harder to bearish geopolitical news, 1.4× harder to bullish earnings, half as much to bullish sentiment, 1.6× harder to momentum and only 0.4× to VIX readings. The weights move toward those values gradually; daily moves are noisy, so the other weights wander a little too, and rarer kinds of news take months to show up."
    : "The first full scan of each trading day is saved as that day's prediction: a forecast of where SPY closes (direction, % change, closing price and range) plus the learned day score. Both are graded after the close against what SPY actually did, and used to adjust the weights. Until then, the yellow \"so far\" numbers show what it would get if SPY closed at the latest price. Scan before the open for the cleanest grading.";
  $("learnReset").disabled = h.demo;

  const improving = st.first_half && st.second_half
    ? `${pct(st.first_half.hit_rate)} → ${pct(st.second_half.hit_rate)}` : "needs 10+ days";
  const tiles = [
    ["Days graded", st.all.count, st.pending ? `${st.pending} waiting for the close` : "none pending"],
    ["Day score direction", pct(st.all.hit_rate), `${st.all.direction_hits}/${st.all.count} calls right`],
    ["Last 20 days", pct(st.last20.hit_rate), st.last20.count ? `avg error ${fmt(st.last20.mean_abs_error, 0)} pts` : "—"],
    ["Average error", st.all.mean_abs_error == null ? "–" : `${fmt(st.all.mean_abs_error, 0)} pts`, "predicted vs actual, -100..100 scale"],
    ["Getting better?", improving, "accuracy, first half → second half"],
    ...(st.checkpoints?.count ? [["Checkpoints", pct(st.checkpoints.hit_rate),
      `${st.checkpoints.direction_hits}/${st.checkpoints.count} later scans right on the move after them`]] : []),
  ];
  const cs = st.charts || {};
  $("chartGrades").innerHTML = ["1d", "5d", "120"].map((s) => {
    const c = cs[s];
    if (!c) return "";
    const best = c.count && Object.values(cs).every((o) => !o.count || o.hit_rate <= c.hit_rate);
    return `<div class="chart-grade${best && Object.values(cs).filter((o) => o.count).length > 1 ? " best" : ""}">
      <div class="cg-name">${FRAME_INFO[s].name} <span class="muted small">· ${c.days === 1 ? "vs that day" : `vs next ${c.days} days`}</span></div>
      <div class="tile-score">${c.count ? pct(c.hit_rate) : "–"}</div>
      <div class="muted small">${c.count ? `${c.hits}/${c.count} calls right · avg error ${fmt(c.mean_abs_error, 0)} pts${c.last20_hit_rate != null && c.count > 20 ? ` · last 20: ${pct(c.last20_hit_rate)}` : ""}` : "no graded days yet"}${c.pending ? ` · ${c.pending} waiting` : ""}</div></div>`;
  }).join("");
  renderInputs(h);
  $("histStats").innerHTML = tiles.map(([t, v, sub]) =>
    `<div class="card"><div class="card-title">${esc(t)}</div><div class="tile-score">${esc(v)}</div><div class="muted small">${esc(sub)}</div></div>`).join("");

  const series = [
    { key: "predicted", label: "Predicted (overall score)", color: "#efefef", width: 2 },
    { key: "actual", label: "Actual market move", color: "#338ced", width: 2 },
  ];
  $("histLegend").innerHTML = series.map((s) => `<span><i style="background:${s.color}"></i>${s.label}</span>`).join("");
  const rows = graded.map((p) => ({ date: p.target_date, predicted: p.overall, actual: p.outcome.judged_score ?? p.outcome.actual_score }));
  if (rows.length) lineChart($("histChart"), rows, series, { zeroLine: true, yDomain: [-100, 100], valueFmt: (v) => signed(v) });
  else $("histChart").innerHTML = "<div class='muted small' style='padding:40px 0'>No graded days yet. Run a full scan in pre-market or during the session; at the final grade time after the close (Settings → Final grade) it's graded against SPY's close and the weights start learning.</div>";

  const names = Object.fromEntries(h.categories.map((c) => [c.key, c.name]));
  const multCell = (m) => {
    const dev = Math.max(-1, Math.min(1, Math.log(m) / Math.log(3))); // ×3 or ×1/3 fills the bar
    return `<div class="mult"><div class="mult-bar"><div class="mid"></div><div class="fill ${dev >= 0 ? "up" : "down"}" style="width:${Math.abs(dev) * 50}%"></div></div>
      <span>×${fmt(m, 2)}</span></div>`;
  };
  $("weightsTable").innerHTML = `<tr><th>Category</th><th>Bearish news</th><th>Bullish news</th></tr>` +
    h.categories.map((c) => {
      const m = h.model.multipliers[c.key] || { pos: 1, neg: 1 };
      return `<tr><td>${esc(names[c.key])}</td><td>${multCell(m.neg)}</td><td>${multCell(m.pos)}</td></tr>`;
    }).join("");
  const tm = h.model.tech_multipliers || {};
  $("techWeightsTable").innerHTML = `<tr><th>Chart part</th><th>Bearish reading</th><th>Bullish reading</th></tr>` +
    (h.tech_parts || []).map((c) => {
      const m = tm[c.key] || { pos: 1, neg: 1 };
      return `<tr><td>${esc(c.name)}</td><td>${multCell(m.neg)}</td><td>${multCell(m.pos)}</td></tr>`;
    }).join("");
  const b = h.model.blend;
  $("blendRow").innerHTML = `<h4>News vs. chart</h4><div>News <strong>${Math.round(b.news * 100)}%</strong> · SPY technicals <strong>${Math.round(b.technicals * 100)}%</strong>
    <span class="muted small">· ${h.model.updates || 0} learning update${h.model.updates === 1 ? "" : "s"}</span></div>
    <h4>Chart mix</h4><p class="muted small">How much each chart counts in the technical score. Each trading style (Settings → What I trade) learns its own mix from the predictions graded its way.</p>
    <table class="weights">${["0dte", "1-2dte", "weekly"].filter((k) => h.model.chart_mixes?.[k]).map((k) => {
      const m = h.model.chart_mixes[k], tot = ["1d", "5d", "120"].reduce((a, s) => a + (m[s] || 0), 0) || 1;
      return `<tr${k === h.trade_style ? ` class="current-style"` : ""}><td>${esc(h.style_names?.[k] || k)}${k === h.trade_style ? ` <span class="muted small">· in use</span>` : ""}</td>
        ${["1d", "5d", "120"].map((s) => `<td>${FRAME_INFO[s].name} <strong>${Math.round((m[s] || 0) / tot * 100)}%</strong></td>`).join("")}</tr>`;
    }).join("")}</table>`;

  const log = (h.model.log || []).slice().reverse();
  $("learnLog").innerHTML = log.length ? log.map((l) => `<div class="entry">
      <strong>${esc(shortDate(l.target_date))}</strong> – predicted ${signed(l.predicted)}, actual ${signed(l.actual)} (SPY ${l.return_pct >= 0 ? "+" : ""}${fmt(l.return_pct, 2)}%)
      ${l.changes.length ? `<ul>${l.changes.map((c) => `<li>${esc(c.text)}</li>`).join("")}</ul>` : `<div class="muted small">Prediction was close – no meaningful changes.</div>`}
    </div>`).join("") : "<div class='muted small'>The model hasn't learned anything yet – it starts after the first graded day.</div>";

  predRegistry.clear();
  const tfCell = (p) => `<td class="tf-scores">${["1d", "5d", "120"].map((s) => {
    const sc = s === "120" ? p.tech_score : p.tech_frames?.[s]?.score;
    const late = s !== "120" ? lateNote(p.tech_frames?.[s]) : "";
    const g = p.chart_grades?.[s];
    const mark = g ? `<sup class="hit ${g.hit ? "yes" : "no"}">${g.hit ? "✓" : "✗"}</sup>` : "";
    const tip = g ? `${FRAME_INFO[s].name}: ${signed(sc)} vs actual ${signed(g.actual_score)} over ${g.days === 1 ? "the day" : `${g.days} days`} (SPY ${g.return_pct >= 0 ? "+" : ""}${fmt(g.return_pct, 2)}%) – ${g.hit ? "right" : "wrong"}`
      : `${FRAME_INFO[s].name} chart${late ? ` – ${late}` : sc != null ? " – not graded yet"
        : ` – not saved for this day${p.tech_frames_missing?.[s] ? `: ${p.tech_frames_missing[s]}` : ""}`}`;
    return `<span title="${esc(tip)}">${sc == null ? "<span class='muted'>–</span>" : `<span class="${tone(sc)}-text">${signed(sc)}</span>${mark}${late ? "<sup class='muted'>*</sup>" : ""}`}</span>`;
  }).join("")}</td>`;
  $("predTable").innerHTML = `<tr><th>Day</th><th title="The day's forecast of SPY's close, made by the first full scan: % change from the previous close and the closing price. ✓/✗ = direction right or wrong at the close">Close forecast</th><th title="The learned day score (-100..100) that is graded and learned from">Day score</th><th title="Technical score on the 1 Day, 1 Week and 120 Sessions charts at scan time">Chart scores 1D · 1W · 120</th><th>SPY move</th><th title="The move after the scan on the day-score scale (40 = one expected move): what the prediction is graded and learned on. For a scan before the open it leaves out the overnight gap it could already see">Actual</th><th title="Actual minus the day score">Error</th><th>Call</th></tr>` +
    (h.predictions.slice().reverse().slice(0, state.showAllPreds ? undefined : 60).map((p) => {
      predRegistry.set(p.target_date, p);
      const o = p.outcome;
      const v = p.preview;
      if (!o && v) {  // waiting for the close: show where it stands right now, marked as not final
        return `<tr class="clickable pending-row" data-pred="${esc(p.target_date)}" tabindex="0" role="button">
        <td>${esc(shortDate(p.target_date))} <span class="live-tag">so far</span></td>
        ${fcCell(p)}
        <td><strong class="${tone(p.overall)}-text">${signed(p.overall)}</strong> <span class="muted small">${esc(p.label)}</span></td>
        ${tfCell(p)}
        <td>${pctMove(v.return_pct)} <span class="muted small">${esc(previewSource(v))}</span>${afterScanNote(v)}</td>
        <td>${judgedCell(v)}</td>
        <td>${signed(v.error)}</td>
        <td><span class="hit ${v.direction_hit ? "yes" : "no"} soft">${v.direction_hit ? "✓ on track" : "✗ off track"}</span></td></tr>`;
      }
      const late = (p.timing?.kind === "after-open"
        ? ` <span class="time-tag" title="Scanned ${p.timing.minutes_after_open} min after the open – judged on the move after the scan">after open</span>` : "")
        + (o?.surprise ? ` <span class="time-tag surprise-tag" title="Big news after the scan explains ${signed(o.surprise.explained)} of the move – the learning didn't blame the morning inputs for it">surprise day</span>` : "");
      return `<tr class="clickable" data-pred="${esc(p.target_date)}" tabindex="0" role="button">
        <td>${esc(shortDate(p.target_date))}${late}</td>
        ${fcCell(p)}
        <td><strong class="${tone(p.overall)}-text">${signed(p.overall)}</strong> <span class="muted small">${esc(p.label)}</span></td>
        ${tfCell(p)}
        <td>${o ? `${pctMove(o.return_pct)}${o.horizon === "0dte" ? ` <span class="muted small">open→close</span>` : o.days > 1 ? ` <span class="muted small">5 days</span>` : ""}${afterScanNote(o)}` : `<span class='muted'>${horizonDays(p) > 1 ? "waiting for 5 days" : "waiting for close"}</span>`}</td>
        <td>${o ? judgedCell(o) : ""}</td>
        <td>${o ? signed(o.error) : ""}</td>
        <td>${o ? `<span class="hit ${o.direction_hit ? "yes" : "no"}">${o.direction_hit ? "✓ right" : "✗ wrong"}</span>` : ""}</td></tr>`;
    }).join("") || `<tr><td colspan="8" class="muted">No predictions yet – run a full scan during pre-market or the trading session.</td></tr>`)
    + (h.predictions.length > 60 && !state.showAllPreds
      ? `<tr><td colspan="8"><button class="btn" id="showAllPreds">Show all ${h.predictions.length} days</button></td></tr>` : "");
  if ($("showAllPreds")) $("showAllPreds").onclick = () => { state.showAllPreds = true; renderHistoryTab(state.hist); };
}

/* The score a day is graded on: the move after the scan (what the prediction couldn't see yet). */
function judgedCell(o) {
  const sc = o.judged_score ?? o.actual_score, lbl = o.judged_label || o.actual_label;
  return `<strong class="${tone(sc)}-text">${signed(sc)}</strong> <span class="muted small">${esc(lbl)}</span>`;
}
function afterScanNote(o) {  // "· +0.31% after the scan" when part of the move was already known
  const a = o.after_scan;
  if (!a || Math.abs(a.known_pct) < 0.05) return "";
  return `<div class="muted small" title="SPY had already moved ${pct2(a.known_pct)} when the scan ran, so the prediction is graded on the move after it">${pct2(a.return_pct)} after the scan</div>`;
}

const predRegistry = new Map();
function frameBreakdownHtml(f) {  // a saved 1-day / 1-week breakdown
  const I = f.indicators || {};
  const ind = [["RSI", I.rsi14, 1], ["MACD hist", I.macd_hist, 3], ["EMA 9", I.ema9, 2], ["EMA 21", I.ema21, 2],
    ["SMA 20", I.sma20, 2], ["SMA 50", I.sma50, 2]].filter(([, v]) => v != null).map(([k, v, d]) => `${k} ${fmt(v, d)}`).join(" · ");
  return `<div class="numbers">Score ${signed(f.score)}${f.label ? ` ${esc(f.label)}` : ""}${f.trend ? ` · ${esc(f.trend)}` : ""}${f.as_of ? ` · bar of ${esc(fmtDateTime(f.as_of))}` : ""}</div>
    <table class="kv">${f.components.map((c) => `<tr><td>${esc(c.name)} <span class="muted small">(${Math.round(c.weight * 100)}%)</span>
      ${c.reasons?.length ? `<div class="muted small">${c.reasons.map(esc).join("<br>")}</div>` : c.detail ? `<div class="muted small">${esc(c.detail)}</div>` : ""}</td>
      <td>${c.quiet ? `<span class="muted">quiet</span>` : `<strong class="${tone(c.score)}-text">${signed(c.score)}</strong>`}</td></tr>`).join("")}</table>
    ${ind ? `<div class="muted small" style="margin-top:6px">${esc(ind)}</div>` : ""}`;
}

function chartGradeHtml(p, span) {  // how this chart's score did against the move it was about
  const sc = span === "120" ? p.tech_score : p.tech_frames?.[span]?.score;
  if (sc == null) return "";
  const g = p.chart_grades?.[span];
  const days = span === "5d" ? 5 : 1;
  if (!g) {
    return `<p class="small muted chart-grade-line">Grade: waiting – ${days === 1 ? "graded after the close on this day" : "graded after the close on the 5th trading day from this one"}.</p>`;
  }
  return `<p class="small chart-grade-line">Graded against SPY's move ${days === 1 ? "that day" : `over ${days} trading days (to ${esc(shortDate(g.end_date))})`}:
    ${g.return_pct >= 0 ? "+" : ""}${fmt(g.return_pct, 2)}% = actual <strong class="${tone(g.actual_score)}-text">${signed(g.actual_score)}</strong>
    vs this chart's ${signed(sc)} · error ${signed(g.error)} · <span class="hit ${g.hit ? "yes" : "no"}">${g.hit ? "✓ right" : "✗ wrong"}</span></p>`;
}

function techFramesHtml(p, span) {
  const tabs = ["1d", "5d", "120"].map((s) => {
    const sc = s === "120" ? p.tech_score : p.tech_frames?.[s]?.score;
    return `<button type="button" class="frame-chip${s === span ? " active" : ""}" data-pred-frame="${s}">${FRAME_INFO[s].name}
      <strong class="${sc == null ? "muted" : tone(sc)}-text">${sc == null ? "–" : signed(sc)}</strong></button>`;
  }).join("");
  const body = span === "120" ? techBreakdownHtml(p)
    : p.tech_frames?.[span] ? frameBreakdownHtml(p.tech_frames[span])
    : `<p class="muted small">The ${FRAME_INFO[span].name} breakdown wasn't saved for this day${p.tech_frames_missing?.[span]
      ? ` (${esc(p.tech_frames_missing[span])} at scan time)` : " (predictions save it from the update that added it)"}.</p>`;
  const late = span !== "120" ? lateNote(p.tech_frames?.[span]) : "";
  return `<div class="frame-tabs">${tabs}</div><div class="muted small">${FRAME_INFO[span].name} chart · ${FRAME_INFO[span].bars}${span === "120" ? " – the score used in the prediction and the learning" : ""}</div>${late ? `<div class="muted small">Not in the first scan: ${esc(late)}.</div>` : ""}${chartGradeHtml(p, span)}${body}`;
}

function techBreakdownHtml(p) {
  if (!p.tech_components?.length) {
    return `<p class="muted small">Technical score ${signed(p.tech_score)}. The breakdown by part wasn't saved for this day (predictions save it from the update that added it).</p>`;
  }
  const raw = p.tech_raw ?? p.tech_score;
  const I = p.tech_indicators || {};
  const ind = [["RSI", I.rsi14, 1], ["MACD hist", I.macd_hist, 3], ["VIX", I.vix, 1], ["SMA 20", I.sma20, 2],
    ["SMA 50", I.sma50, 2], ["SMA 200", I.sma200, 2]].filter(([, v]) => v != null)
    .map(([k, v, d]) => `${k} ${fmt(v, d)}`).join(" · ");
  return `<div class="numbers">Score ${signed(p.tech_score)}${Math.round(raw) !== Math.round(p.tech_score) ? ` (${signed(raw)} before learned weights)` : ""}${p.tech_trend ? ` · ${esc(p.tech_trend)}` : ""}</div>
    <table class="kv">${p.tech_components.map((c) => `<tr><td>${esc(c.name)} <span class="muted small">(${Math.round(c.weight * 100)}%)</span>
      ${c.detail ? `<div class="muted small">${esc(c.detail)}</div>` : ""}</td>
      <td><strong class="${tone(c.score)}-text">${signed(c.score)}</strong></td></tr>`).join("")}</table>
    ${ind ? `<div class="muted small" style="margin-top:6px">${esc(ind)}</div>` : ""}`;
}

/* A chart score the first scan of the day couldn't save, filled in by a later scan that day. */
function lateNote(f) {
  if (!f?.added_at) return "";
  return f.added_after_open
    ? `added by the ${fmtTime(f.added_at)} scan, after the open – shown only, not graded or learned from`
    : `added by the ${fmtTime(f.added_at)} scan (before the open)`;
}

function timingHtml(p) {
  const t = p.timing;
  if (!t) return "";
  const at = esc(fmtTime(p.scanned_at));
  return t.kind === "after-open"
    ? `<span class="time-tag">after open</span> Scanned at ${at}, ${t.minutes_after_open} min after the open: part of the day was already known, so it is judged on SPY's move after the scan.`
    : `<span class="time-tag">before open</span> Scanned at ${at}, before the open – a true forecast.`;
}
function inputGradesHtml(p) {  // was each input right? (only inputs that took a side get a ✓ or ✗)
  const g = p.component_grades || {};
  const keys = Object.keys(g);
  if (!keys.length) return "";
  const names = Object.fromEntries((state.hist?.categories || []).map((c) => [`cat:${c.key}`, c.name]));
  (state.hist?.tech_parts || []).forEach((c) => { names[`part:${c.key}`] = c.name; });
  Object.assign(names, { news: "News score", tech: "SPY technicals (as used)", "chart:1d": "1 Day chart", "chart:5d": "1 Week chart", "chart:120": "120 Sessions chart" });
  const cell = (k) => {
    const x = g[k];
    const mark = !x.side ? `<span class="muted small">no call</span>` : `<span class="hit ${x.hit ? "yes" : "no"}">${x.hit ? "✓" : "✗"}</span>`;
    return `<tr><td>${esc(names[k] || k)}</td><td class="${tone(x.score)}-text">${signed(x.score)}</td><td>${mark}</td></tr>`;
  };
  const right = keys.filter((k) => g[k].side && g[k].hit).length, sides = keys.filter((k) => g[k].side).length;
  return `<details class="comp-why"><summary>How each input did (${right} of ${sides} that took a side were right)</summary>
    <table class="weights input-grades">${keys.map(cell).join("")}</table></details>`;
}
function laterNewsHtml(p, names) {  // headlines out after the scan: news this prediction couldn't have seen
  const n = p.later_news || [];
  if (!n.length) return "";
  const item = (x) => `<li><span class="muted small">${esc(fmtTime(x.published))} · ${esc(names[x.category] || x.category)}</span> ${esc(x.title)}</li>`;
  const pre = n.filter((x) => x.phase === "before-open"), ses = n.filter((x) => x.phase === "session");
  const sp = p.surprise || {}, so = p.outcome?.surprise;
  const scored = sp.status === "scored"
    ? `<p>${so ? `<span class="time-tag surprise-tag">surprise day</span> ` : ""}Scored at the final grade: <strong class="${tone(sp.score)}-text">${signed(sp.score)}</strong>${sp.headline ? ` – ${esc(sp.headline)}` : ""}.
       ${so ? `It explains ${signed(so.explained)} of the move, so the model learned from ${signed(so.learned_on)} instead of ${signed(so.learned_on + so.explained)}. The morning scores stay as they were, and the day still counts as ${p.outcome.direction_hit ? "a right" : "a wrong"} call.`
        : p.outcome ? "It doesn't explain the miss, so the model learned from the full move." : ""}</p>`
    : sp.status === "failed" ? `<p class="muted small">The AI couldn't score this news at the final grade, so the learning uses the full move.</p>`
    : `<p class="muted small">Scored by the AI at the final grade, after the close.</p>`;
  return `<h4>News after the scan</h4><p class="muted small">Found by quick updates and the final grade's last check – the prediction couldn't have known these.</p>${scored}
    ${pre.length ? `<div class="muted small">Before the open</div><ul>${pre.map(item).join("")}</ul>` : ""}
    ${ses.length ? `<div class="muted small">During the session</div><ul>${ses.map(item).join("")}</ul>` : ""}`;
}

/* The day's prediction and every later full scan (checkpoint): time, SPY, the day score, what
   changed since the point before, and once graded the move after it and whether the call was right. */
function timelineHtml(p, names) {
  const cps = p.checkpoints || [];
  if (!cps.length) return "";
  const pts = [{ ...p, first: true }, ...cps];
  const rows = pts.map((x, i) => {
    const before = i ? pts[i - 1] : null;
    const moved = before ? (x.categories || []).map((c) => {
      const b = (before.categories || []).find((y) => y.key === c.key);
      return b && Math.abs(c.score - b.score) >= 10 ? `${names[c.key] || c.key} ${signed(b.score)}→${signed(c.score)}` : null;
    }).filter(Boolean) : [];
    const what = x.first ? "The day's prediction" : moved.length ? moved.join(", ") : "No news category moved 10+ points";
    const o = x.outcome;
    const after = o ? `${pct2(o.judged_pct ?? o.return_pct)} <span class="hit ${o.direction_hit ? "yes" : "no"}">${o.direction_hit ? "✓" : "✗"}</span>` : `<span class="muted">waiting</span>`;
    return `<tr><td>${esc(fmtTime(x.scanned_at))}</td><td class="num">${x.spy_at_scan ? fmt(x.spy_at_scan, 2) : "–"}</td>
      <td class="num"><strong class="${tone(x.overall)}-text">${signed(x.overall)}</strong></td>
      <td class="small">${esc(what)}<div class="muted small">News ${signed(x.news_score)} · charts ${signed(x.tech_mix_score ?? x.tech_score)}</div></td>
      <td class="num">${after}</td></tr>`;
  }).join("");
  return `<h4>Through the day</h4>
    <p class="muted small">Every full scan after the first is a checkpoint. At the final grade each one is graded on SPY's move after it, and the learning takes a smaller step from it.</p>
    <table class="kv timeline"><tr class="muted small"><td>Scan</td><td class="num">SPY</td><td class="num">Score</td><td>What changed</td><td class="num">After it</td></tr>${rows}</table>`;
}

function openPrediction(p, anchor) {
  const names = Object.fromEntries((state.hist?.categories || []).map((c) => [c.key, c.name]));
  const o = p.outcome;
  $("modalBody").innerHTML = `
    <div class="meta"><span>Prediction for ${esc(new Date(p.target_date + "T12:00:00").toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric", year: "numeric" }))}</span></div>
    <h3 id="modalTitle">Day score <span class="${tone(p.overall)}-text">${signed(p.overall)} ${esc(p.label)}</span></h3>
    <div class="numbers">News ${signed(p.news_score)} · SPY technicals ${signed(p.tech_mix_score ?? p.tech_score)}${p.expected_move_pct ? ` · expected move ±${fmt(p.expected_move_pct, 2)}%` : ""}</div>
    ${p.chart_mix ? `<div class="muted small">Technicals = learned chart mix: ${esc(["1d", "5d", "120"].filter((s) => p.chart_mix[s] != null)
      .map((s) => `${FRAME_INFO[s].name} ${signed(s === "120" ? p.tech_score : p.tech_frames?.[s]?.score)} × ${Math.round(p.chart_mix[s] * 100)}%`).join(" · "))}</div>` : ""}
    ${p.horizon && !(!o && p.preview) ? `<div class="muted small">Graded as ${esc(horizonText(p))}.</div>` : ""}
    <div class="muted small">${timingHtml(p)}</div>
    ${forecastHtml(p)}
    <h4>${o || !p.preview ? "What actually happened" : "So far"}</h4>
    ${o ? `<p>${o.horizon === "0dte" ? `SPY went from the ${fmt(o.prev_close, 2)} open to a ${fmt(o.close, 2)} close`
      : o.days > 1 ? `Over the 5 trading days to ${esc(shortDate(o.end_date))} SPY went from ${fmt(o.prev_close, 2)} to ${fmt(o.close, 2)}`
      : `SPY closed at ${fmt(o.close, 2)}`} (${o.return_pct >= 0 ? "+" : ""}${fmt(o.return_pct, 2)}%), an actual score of
       <strong class="${tone(o.actual_score)}-text">${signed(o.actual_score)} ${esc(o.actual_label)}</strong>.
       Graded on <strong class="${tone(o.judged_score ?? o.actual_score)}-text">${signed(o.judged_score ?? o.actual_score)}</strong>: error ${signed(o.error)} · <span class="hit ${o.direction_hit ? "yes" : "no"}">${o.direction_hit ? "✓ right call" : "✗ wrong call"}</span></p>
       ${o.after_scan && Math.abs(o.after_scan.known_pct) >= 0.05 ? `<p class="muted small">SPY had already moved ${o.after_scan.known_pct >= 0 ? "+" : ""}${fmt(o.after_scan.known_pct, 2)}% by the time of the scan (a reaction, not a prediction). After the scan SPY went ${o.after_scan.return_pct >= 0 ? "+" : ""}${fmt(o.after_scan.return_pct, 2)}% (actual ${signed(o.after_scan.actual_score)}) – that is what the grade, the learning and the input report judge.</p>` : ""}`
      : p.preview ? `<p class="muted small"><span class="live-tag">so far</span> Not graded yet – this is where it stands right now.</p>${previewHtml(p, true)}`
      : `<p class="muted">Not graded yet – waiting for ${horizonDays(p) > 1 ? "the close 5 trading days on" : "the close on this day"}.</p>`}
    ${p.review?.text ? `<h4>Why it was ${(p.forecast?.result ? p.forecast.result.direction_hit : o?.direction_hit) ? "right" : "wrong"}</h4>
      <p class="review-text">${esc(p.review.text)}</p><div class="muted tiny">${p.review.by === "ai" ? "Written by the local AI from the grading's facts" : "From the grading's facts"} after the close; also sent to your phone.</div>` : ""}
    ${timelineHtml(p, names)}
    ${inputGradesHtml(p)}
    ${laterNewsHtml(p, names)}
    <h4>SPY technicals at the time</h4>
    <div id="predFrames" data-date="${esc(p.target_date)}">${techFramesHtml(p, "120")}</div>
    <h4>News category scores at the time</h4>
    <table class="kv">${p.categories.map((c) => `<tr><td>${esc(names[c.key] || c.key)}${modeTag(c)}<div class="muted small">${esc(c.headline || "")}</div>
      ${c.news_times?.after_open ? `<div class="muted small">${c.news_times.after_open} of ${c.news_times.count} headlines came out after the open</div>` : ""}</td>
      <td><strong class="${tone(c.score)}-text">${signed(c.score)}</strong></td></tr>`).join("")}</table>
    ${p.adjustments ? `<h4>What the model learned</h4>${p.adjustments.length
      ? `<ul>${p.adjustments.map((a) => `<li>${esc(a.text)}</li>`).join("")}</ul>` : `<p class="muted">No meaningful changes.</p>`}` : ""}
    ${state.hist?.demo ? "" : `<div class="pred-delete"><button type="button" class="btn danger-btn" data-delete-pred="${esc(p.target_date)}">Delete this prediction</button>
      <span class="muted small" id="deleteMsg">${o ? "It has been graded, so the learning will be rebuilt without it." : "Not graded yet, so the learning isn't affected."}</span></div>`}
    <div class="bubble-ask"><button type="button" class="ask-btn" data-ask="${esc(`Explain the prediction for ${p.target_date}: why was it ${signed(p.overall)}${o ? `, and why was it ${o.direction_hit ? "right" : "wrong"}` : ""}?`)}">Ask AI about this day</button></div>`;
  showModal(anchor);
}
$("modalBody").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-pred-frame]");
  const box = $("predFrames");
  if (!b || !box) return;
  box.innerHTML = techFramesHtml(predRegistry.get(box.dataset.date), b.dataset.predFrame);
  placeBubble();
});
document.addEventListener("click", (ev) => {
  const row = ev.target.closest("[data-pred]");
  if (row) openPrediction(predRegistry.get(row.dataset.pred), row);
});
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && ev.target.dataset?.pred) openPrediction(predRegistry.get(ev.target.dataset.pred), ev.target);
});
$("modalBody").addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-delete-pred]");
  if (!b) return;
  const day = b.dataset.deletePred, p = predRegistry.get(day);
  const when = new Date(day + "T12:00:00").toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
  if (!confirm(`Delete the prediction for ${when}?${p?.outcome ? " It was already graded, so the learned weights will be rebuilt as if that day never happened." : ""} This can't be undone.`)) return;
  b.disabled = true;
  const msg = $("deleteMsg");
  if (msg) { msg.textContent = "Deleting…"; msg.className = "muted small"; }
  try {
    const out = await api(`/api/history/${encodeURIComponent(day)}`, { method: "DELETE" });
    // Take it off every part of the page right away, then reload everything from the program.
    predRegistry.delete(day);
    if (state.hist) {
      state.hist.predictions = state.hist.predictions.filter((x) => x.target_date !== day);
      renderHistoryTab(state.hist);
    }
    closeModal();
    if (out.warning) showError(out.warning);
    await loadHistory();
    loadDashboard();
  } catch (e) {
    b.disabled = false;
    if (msg) { msg.textContent = `Couldn't delete it: ${e.message}`; msg.className = "bear-text small"; }
    else showError(e.message);
  }
});
$("learnReset").onclick = async () => {
  if (!confirm("Reset all learned weights back to 1.00 and the default news/technicals blend? Your prediction history is kept.")) return;
  try { await api("/api/learning/reset", { method: "POST" }); loadHistory(); loadDashboard(); }
  catch (e) { showError(e.message); }
};

/* ---------------- scan ---------------- */
function showError(msg) { $("errorBanner").textContent = msg; $("errorBanner").hidden = false; }

let lastScanState = null;
/* Where a full scan's time went: news download, the AI scoring the categories, the AI summary,
   and how fast the model writes (a slow speed usually means it doesn't fit in the graphics card). */
const secs = (x) => (x >= 60 ? `${Math.floor(x / 60)} min ${Math.round(x % 60)} s` : `${Math.round(x)} s`);
function timingText(t) {
  if (!t) return "";
  const parts = [];
  if (t.news_s != null) parts.push(`news download ${secs(t.news_s)}`);
  if (t.scoring_s != null) parts.push(`news + AI scoring ${secs(t.scoring_s)}`);
  if (t.summary_s != null) parts.push(`AI summary ${secs(t.summary_s)}`);
  if (t.load_s >= 2) parts.push(`loading the model ${secs(t.load_s)}`);
  if (t.tokens_per_s) parts.push(`AI speed ${Math.round(t.tokens_per_s)} tokens/s · ${t.tokens} tokens written`);
  return parts.length ? ` · ${parts.join(" · ")}` : "";
}

function renderScan(s) {
  lastScanState = s;
  const bar = $("scanBar");
  // While a scan runs, the same button stops it (except in the last second or two, while it saves).
  const btn = $("scanBtn");
  btn.disabled = !!(s.running && s.saving);
  btn.textContent = !s.running ? "Run full scan" : s.saving ? "Saving…" : s.message === "Stopping…" ? "Stopping…" : "Stop scan";
  btn.classList.toggle("stop-btn", !!s.running);
  btn.title = s.running ? "Stop this full scan – nothing from it is saved, and you can start a new one any time"
    : "Full AI scan: read and score every news category and write a new briefing – takes a few minutes";
  bar.classList.toggle("done", !s.running && s.status === "done");
  bar.classList.toggle("failed", !s.running && (s.status === "failed" || s.status === "stopped"));
  $("scanClose").hidden = s.running;
  bar.hidden = false;
  if (s.running) {
    $("scanFill").style.width = s.total ? `${(s.step / s.total) * 100}%` : "4%";
    const who = s.trigger === "start-up" ? "Start-up full scan · " : s.trigger === "auto" ? "Scheduled full scan · " : "Full scan · ";
    $("scanMsg").textContent = `${who}${s.message}${s.total ? ` (${s.step}/${s.total})` : ""}`;
  } else if (s.status === "done") {
    const at = s.finished_at ? fmtTime(s.finished_at) : "";
    const took = s.started_at && s.finished_at ? Math.round((new Date(s.finished_at) - new Date(s.started_at)) / 1000) : null;
    const dur = took == null ? "" : took >= 60 ? ` in ${Math.floor(took / 60)} min ${took % 60} s` : ` in ${took} s`;
    $("scanFill").style.width = "100%";
    $("scanMsg").textContent = `✓ Scan finished${at ? ` at ${at}` : ""}${dur} – ` + (s.not_saved
      ? `dashboard and scores are updated. Not saved to Score History: ${s.not_saved}.`
      : s.history_kept_from
      ? `dashboard and scores are updated. Score History keeps today's first scan (${fmtTime(s.history_kept_from)})`
        + (s.checkpoint ? " and saved this one as a checkpoint, graded on the move after it" : "")
        + (s.filled?.length ? ` and added the ${s.filled.map((x) => FRAME_INFO[x].name).join(" and ")} score it was missing` : "")
      : "dashboard, scores and history are updated")
      + incrementalText(s.incremental)
      + (s.forecast ? ` · ${s.history_kept_from ? "New prediction" : "Today's close forecast"}: ${ARROW[s.forecast.direction]} ${pct2(s.forecast.change_pct)} → ${fmt(s.forecast.close, 2)}` : "")
      + ((n) => n ? ` · ${n} event result${n === 1 ? "" : "s"} added to the calendar` : "")((s.results_found?.earnings || 0) + (s.results_found?.releases || 0))
      + (s.final_graded ? ` · Final grade done first: ${s.final_graded} prediction${s.final_graded === 1 ? "" : "s"} graded against the close – see Score History` : "")
      + (s.final_grade_at ? ` · Today's final grade runs at ${fmtTime(s.final_grade_at)}, once the official close is in (leave the program on, or run a full scan after then)` : "")
      + timingText(s.timing);
  } else if (s.status === "failed") {
    $("scanMsg").textContent = "✕ Scan failed – see the message above";
  } else if (s.status === "stopped") {
    $("scanFill").style.width = "0";
    $("scanMsg").textContent = `■ Scan stopped${s.finished_at ? ` at ${fmtTime(s.finished_at)}` : ""} – nothing from it was saved. The dashboard still shows the previous scan.`;
  } else if (s.status === "skipped") {
    $("scanFill").style.width = "0";
    $("scanMsg").textContent = `ℹ ${s.message}`;
  } else {
    bar.hidden = true;
  }
}
$("scanClose").onclick = () => { $("scanBar").hidden = true; };

let pollFailures = 0, scanPolling = false;
async function pollScan() {
  scanPolling = true;
  let s;
  try { s = await api("/api/scan"); pollFailures = 0; }
  catch (e) { // a busy or briefly unreachable server shouldn't freeze the bar: keep checking
    if (++pollFailures <= 20) setTimeout(pollScan, 4000);
    else { scanPolling = false; showError(`Lost contact with the app while scanning: ${e.message}`); }
    return;
  }
  renderScan(s);
  if (s.running) { setTimeout(pollScan, 2500); return; }
  scanPolling = false;
  if (s.error) showError(`Scan failed: ${s.error}`);
  else $("errorBanner").hidden = true;
  await loadDashboard();
  const tab = document.querySelector(".tab.active").dataset.tab;
  if (tab === "history" || tab === "learning") loadHistory();
  if (tab === "calendar") loadCalendar();
}

$("scanBtn").onclick = async () => {
  if (lastScanState?.running) {  // the button reads "Stop scan"
    if (!confirm("Stop the full scan? Nothing from this scan will be saved.")) return;
    try {
      const r = await api("/api/scan/stop", { method: "POST" });
      if (r.result === "stopped") renderScan({ ...lastScanState, message: "Stopping…" });
      if (!scanPolling) { scanPolling = true; setTimeout(pollScan, 800); }
    } catch (e) { showError(e.message); }
    return;
  }
  try {
    await api("/api/scan", { method: "POST" });
    renderScan({ running: true, step: 0, total: 0, message: "Starting scan", trigger: "manual" });
    if (!scanPolling) { scanPolling = true; setTimeout(pollScan, 1500); }
  } catch (e) { showError(e.message); }
};

/* ---------------- settings (gear menu) ---------------- */
let settingsData = null;
async function loadSettings() {
  try {
    settingsData = await api("/api/settings");
    Object.assign(prefs, { timezone: settingsData.timezone, clock: settingsData.clock });
  } catch { /* keep the defaults */ }
}

/* "16:15" as the clock setting shows times: "4:15 PM" (12-hour) or "16:15" (24-hour). */
function hhmmText(hhmm) {
  const [h, m] = hhmm.split(":").map(Number);
  if (prefs.clock === "24h") return hhmm;
  return `${h % 12 || 12}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`;
}

/* A little "i": hover (or tap) shows the explanation in a floating tip, so Settings stays short. */
function info(text) {
  return `<span class="info" tabindex="0" role="img" aria-label="${esc(text)}" data-tip="${esc(text)}">i</span>`;
}
(() => {
  const tip = document.createElement("div");
  tip.className = "tip"; tip.hidden = true; tip.setAttribute("role", "tooltip");
  document.body.appendChild(tip);
  let cur = null;
  const show = (el) => {
    cur = el; tip.textContent = el.dataset.tip; tip.hidden = false;
    const r = el.getBoundingClientRect(), w = tip.offsetWidth, h = tip.offsetHeight;
    const left = Math.max(8, Math.min(r.left + r.width / 2 - w / 2, innerWidth - w - 8));
    const top = r.bottom + 6 + h > innerHeight - 8 ? r.top - h - 6 : r.bottom + 6;
    tip.style.left = `${left}px`; tip.style.top = `${top}px`;
  };
  const hide = () => { cur = null; tip.hidden = true; };
  document.addEventListener("mouseover", (e) => { const el = e.target.closest?.(".info[data-tip]"); if (el) show(el); });
  document.addEventListener("mouseout", (e) => { if (e.target.closest?.(".info[data-tip]")) hide(); });
  document.addEventListener("focusin", (e) => { const el = e.target.closest?.(".info[data-tip]"); el ? show(el) : hide(); });
  document.addEventListener("click", (e) => {  // tap on touch screens; never ticks the checkbox of its row
    const el = e.target.closest?.(".info[data-tip]");
    if (el) { e.preventDefault(); cur === el && !tip.hidden ? hide() : show(el); } else hide();
  }, true);
  document.addEventListener("scroll", hide, true);
})();

function settingsHtml() {
  const s = settingsData;
  if (!s) return `<h3 id="modalTitle">Settings</h3><p class="muted">Settings couldn't be loaded. Is the program still running?</p>`;
  const marketNow = new Date().toLocaleTimeString("en-US", { timeZone: MARKET_TZ, hour: "numeric", minute: "2-digit", hour12: prefs.clock === "12h" });
  return `
    <div class="meta"><span>Saved on this computer · kept every time you open the app</span><span>· Version ${esc(s.app_version || "unknown")}</span></div>
    <h3 id="modalTitle">Settings</h3>
    <div class="set-group">
      <h4>Time</h4>
      <label class="set-row"><span><span>Time zone${info("All times in the app – events, charts, scans, the AI briefing – are shown in this zone.")}</span></span>
        <select data-set="timezone">${Object.entries(s.timezones).map(([v, l]) => opt(v, l, s.timezone)).join("")}</select></label>
      <label class="set-row"><span>Clock</span>
        <select data-set="clock">${opt("12h", "12-hour (2:30 PM)", s.clock)}${opt("24h", "24-hour (14:30)", s.clock)}</select></label>
      <div class="muted small">Now: <strong>${esc(fmtTime(Date.now(), true))}</strong> · Market (New York): ${esc(marketNow)} ET</div>
    </div>
    <div class="set-group">
      <h4>Trading</h4>
      <label class="set-row"><span><span>What I trade${info("Sets how new predictions are graded and which learned chart mix the day score uses. Each choice keeps its own learned mix of the 1 Day, 1 Week and 120 Sessions charts. Predictions already saved keep the grading they were made with.")}</span></span>
        <select data-set="trade_style">${Object.entries(s.trade_styles || {}).map(([v, l]) => opt(v, l, s.trade_style)).join("")}</select></label>
    </div>
    <div class="set-group">
      <h4>Scans</h4>
      <label class="set-row"><span><span>Full scan when the program starts${info("Skipped if one ran in the last hour. After the close only if today's final grade still needs saving")}</span></span>
        <input type="checkbox" data-set="scan_on_start" ${s.scan_on_start ? "checked" : ""}></label>
      <label class="set-row"><span><span>Later scans: only re-score new news${info("The day's first full scan reads and scores everything. Later scans the same day only ask the AI about categories with new headlines (or a release that just came out); the others keep their score. Much faster. Off = every scan re-scores everything")}</span></span>
        <input type="checkbox" data-set="incremental_scans" ${s.incremental_scans ? "checked" : ""}></label>
      <label class="set-row"><span>Scheduled full scan on trading days</span>
        <input type="checkbox" data-set="auto_scan_enabled" ${s.auto_scan_enabled ? "checked" : ""}></label>
      <label class="set-row"><span><span>Scheduled scan time (${esc(tzAbbr())})${info("The day's first scheduled scan")}</span></span>
        <input type="time" data-set="auto_scan_time_local" value="${esc(s.auto_scan_time_local)}" ${s.auto_scan_enabled ? "" : "disabled"}></label>
      <label class="set-row"><span><span>Repeat the full scan${info("After the first one, until the close. Each scan takes a few minutes and keeps the graphics card busy; Score History keeps the day's first scan")}</span></span>
        <select data-set="auto_scan_repeat_minutes" ${s.auto_scan_enabled ? "" : "disabled"}>${(s.repeat_choices || [0]).map((n) => opt(n,
          !n ? "No – once a day" : n < 60 ? `Every ${n} min` : n === 60 ? "Every hour" : `Every ${n / 60} hours`, s.auto_scan_repeat_minutes)).join("")}</select></label>
      <div class="muted small">${s.next_auto_scan ? `Next scheduled full scan: ${esc(nextScanText(s.next_auto_scan))}` : "No scheduled full scan."}</div>
      <label class="set-row"><span><span>Final grade${info("When the day's prediction is graded against the close and the model learns. Runs on its own; if the program is off then, as soon as it starts. A full scan after the close also does it first")}</span></span>
        <select data-set="grade_after_close_minutes">${(s.grade_choices || []).map((c) => opt(c.minutes,
          `${hhmmText(c.local)} ${tzAbbr()} (${c.minutes < 60 ? `${c.minutes} min` : `${c.minutes / 60} h`} after the close)`, s.grade_after_close_minutes)).join("")}</select></label>
      <label class="set-row"><span><span>Quick update (no AI)${info("SPY prices, calendar and new headlines")}</span></span>
        <select data-set="quick_update_minutes">${s.quick_choices.map((n) => opt(n, n ? `Every ${n} min` : "Off", s.quick_update_minutes)).join("")}</select></label>
    </div>
    <div class="set-group">
      <h4>Phone notifications${info("Get the scores on your phone with the free ntfy app (App Store / Google Play, no account). In the app tap +, subscribe to the topic name below, then press Send test. Anyone who knows the name can read it, so keep it private.")}</h4>
      <label class="set-row"><span><span>Topic name${info("Just the name, without “ntfy.sh/”. Not a phone number. Empty = off")}</span></span>
        <input type="text" data-set="notify_topic" value="${esc(s.notify_topic || "")}" placeholder="e.g. spydesk-k7q2m9xw4t" spellcheck="false" autocomplete="off" maxlength="64"></label>
      <div class="set-buttons">
        <button type="button" class="btn" data-notify="new">Make one up</button>
        <button type="button" class="btn" data-notify="test">Send test</button></div>
      <div id="notifyNote" class="small" aria-live="polite"></div>
      <label class="set-row"><span>When to send</span>
        <select data-set="notify_when" ${s.notify_topic ? "" : "disabled"}>${Object.entries(s.notify_choices || {}).map(([v, l]) => opt(v, l, s.notify_when)).join("")}</select></label>
      <label class="set-row"><span><span>Alert me about data problems${info("When a data source stops working or starts sending numbers that don't make sense (two checks in a row), and again when it's fixed. Catches quiet failures before they spoil weeks of predictions")}</span></span>
        <input type="checkbox" data-set="notify_data_problems" ${s.notify_data_problems ? "checked" : ""}></label>
      <label class="set-row"><span><span>Send the final grade${info("After the close, once the day is graded: the date, SPY's close, the morning's guess, whether it was right, and why")}</span></span>
        <input type="checkbox" data-set="notify_final_grade" ${s.notify_final_grade ? "checked" : ""}></label>
      ${s.notify_status?.error ? `<div class="bear-text small">Last notification failed: ${esc(s.notify_status.error)}</div>`
        : s.notify_status?.last_sent ? `<div class="muted small">Last sent ${esc(fmtDateTime(s.notify_status.last_sent))}: ${esc(s.notify_status.last_title)}</div>` : ""}
    </div>
    <div class="set-group">
      <h4>AI</h4>
      <label class="set-row"><span><span>Thinking mode${info("More careful scoring, slower full scans")}</span></span>
        <input type="checkbox" data-set="ai_thinking" ${s.ai_thinking ? "checked" : ""}></label>
      <div id="aiModels">${modelsHtml()}</div>
    </div>
    <div class="set-status muted small" id="setStatus" aria-live="polite">Changes save automatically.</div>`;
}

const opt = (v, label, cur) => `<option value="${esc(v)}" ${String(v) === String(cur) ? "selected" : ""}>${esc(label)}</option>`;
let aiModels = null, pullTimer = null;
function modelsHtml() {
  const m = aiModels;
  if (!m) return `<div class="muted small">Looking for installed models…</div>`;
  if (!m.ollama_ok) return `<div class="muted small">Ollama isn't answering, so the installed models can't be listed. Using ${esc(m.current)}.</div>`;
  const names = m.installed.map((x) => x.name);
  if (!names.includes(m.current)) names.unshift(m.current);
  const sizeOf = (n) => m.installed.find((x) => x.name === n)?.size_gb;
  const pick = `<label class="set-row"><span><span>Model${info("The local AI that scores the news and answers chat. A bigger model reads the news more carefully but full scans take longer. The learning keeps working across a change; give a new model a couple of weeks before judging it in Score History")}</span></span>
    <select data-set="ai_model">${names.map((n) => opt(n, `${n}${sizeOf(n) ? ` (${sizeOf(n)} GB)` : ""}${n === m.default ? " · default" : ""}`, m.current)).join("")}</select></label>`;
  const p = m.pull || {};
  const busy = p.model && !p.done;
  const missing = m.suggested.filter((x) => !x.installed);
  const pulls = missing.map((x) => `<div class="set-row"><span><span>${esc(x.name)}${info(x.note)}</span></span>
    <button type="button" class="btn" data-pull="${esc(x.name)}" ${busy ? "disabled" : ""}>Download</button></div>`).join("");
  const pct = p.total ? Math.round((p.completed / p.total) * 100) : 0;
  const progress = busy ? `<div class="small">Downloading ${esc(p.model)}: ${pct ? `${pct}%` : esc(p.status || "starting")}
      <div class="bar"><span style="width:${pct}%"></span></div><span class="muted">You can keep using the app. Pick it above when it's done.</span></div>`
    : p.error ? `<div class="bear-text small">Download of ${esc(p.model)} failed: ${esc(p.error)}</div>`
    : p.model && p.status === "success" ? `<div class="bull-text small">${esc(p.model)} is downloaded. Pick it in Model above.</div>` : "";
  return pick + pulls + progress;
}

async function loadModels() {
  try { aiModels = await api("/api/ai/models"); } catch { aiModels = { ollama_ok: false, current: "?" }; }
  const box = $("aiModels");
  if (box) box.innerHTML = modelsHtml();
  clearTimeout(pullTimer);
  if (aiModels.pull?.model && !aiModels.pull.done && box) pullTimer = setTimeout(loadModels, 1500);
}

function nextScanText(when) {
  const d = new Date(when), today = dayIn(prefs.timezone), day = dayIn(prefs.timezone, when);
  return `${day === today ? "today" : d.toLocaleDateString("en-US", { timeZone: prefs.timezone, weekday: "short", month: "short", day: "numeric" })} at ${fmtTime(when)}`;
}

function openSettings(anchor) {
  $("modalBody").innerHTML = settingsHtml();
  showModal(anchor);
  loadModels();
}

function rerenderTimes() {  // after a time zone / clock change, redraw everything that shows a time
  if (state.dash) renderDashboard(state.dash);
  const tab = document.querySelector(".tab.active").dataset.tab;
  if (tab === "spy" && state.dash) renderPriceChart(false);
  if (state.cal) renderCalendar();
  if (state.hist) renderHistoryTab(state.hist);
  if (!$("scanBar").hidden && lastScanState) renderScan(lastScanState);
}

$("modalBody").addEventListener("change", async (ev) => {
  const el = ev.target.closest("[data-set]");
  if (!el) return;
  const key = el.dataset.set;
  const value = el.type === "checkbox" ? el.checked
    : ["quick_update_minutes", "grade_after_close_minutes", "auto_scan_repeat_minutes"].includes(key) ? Number(el.value) : el.value;
  if (key === "auto_scan_time_local" && !value) return;  // half-typed time
  const status = $("setStatus");
  status.textContent = "Saving…";
  try {
    settingsData = await api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ [key]: value }) });
    const timeChanged = settingsData.timezone !== prefs.timezone || settingsData.clock !== prefs.clock;
    Object.assign(prefs, { timezone: settingsData.timezone, clock: settingsData.clock });
    if (timeChanged || ["auto_scan_enabled", "auto_scan_repeat_minutes", "auto_scan_time_local"].includes(key)) {
      const focusKey = key;
      $("modalBody").innerHTML = settingsHtml();  // labels inside the bubble show times too
      $("modalBody").querySelector(`[data-set="${focusKey}"]`)?.focus();
    }
    if (key === "ai_model") loadModels();
    if (key === "notify_topic") {  // not re-drawn: a "Send test" click may be on its way
      const sel = $("modalBody").querySelector('[data-set="notify_when"]');
      if (sel) sel.disabled = !settingsData.notify_topic;
      if (settingsData.notify_topic && settingsData.notify_topic !== value.trim()) {  // e.g. "ntfy.sh/Name" typed
        el.value = settingsData.notify_topic;
        notifyNote(`Kept just the topic name: <b>${esc(settingsData.notify_topic)}</b> (the “ntfy.sh/” part isn't needed).
          In the ntfy app, subscribe to <b>${esc(settingsData.notify_topic)}</b>.`, "bull");
      }
    }
    if (timeChanged) rerenderTimes();
    if (key === "trade_style" || key === "grade_after_close_minutes") { loadDashboard(); if (state.hist) loadHistory(); }
    if (key === "quick_update_minutes" && state.dash) { state.dash.quick.interval_minutes = settingsData.quick_update_minutes; renderNewsWatch(state.dash); }
    $("setStatus").textContent = "Saved ✓";
    $("setStatus").className = "set-status bull-text small";
  } catch (e) {
    $("setStatus").textContent = `Couldn't save: ${e.message}`;
    $("setStatus").className = "set-status bear-text small";
    if (key === "notify_topic") notifyNote(esc(e.message), "bear");
  }
});
$("settingsBtn").onclick = () => openSettings($("settingsBtn"));
function notifyNote(html, tone = "muted") {  // messages about phone notifications, right under their buttons
  const el = $("notifyNote");
  if (!el) return;
  el.innerHTML = html;
  el.className = `small notify-note ${tone === "muted" ? "muted" : `${tone}-text`}`;
}
$("modalBody").addEventListener("click", async (ev) => {
  const pull = ev.target.closest("[data-pull]");
  if (pull) {
    pull.disabled = true;
    try {
      await api("/api/ai/pull", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model: pull.dataset.pull }) });
    } catch (e) { $("setStatus").textContent = `Download didn't start: ${e.message}`; }
    loadModels();
    return;
  }
  const b = ev.target.closest("[data-notify]");
  if (!b) return;
  const input = $("modalBody").querySelector('[data-set="notify_topic"]');
  const status = $("setStatus");
  if (b.dataset.notify === "new") {
    try {
      const { topic } = await api("/api/notify/new-topic");
      settingsData = await api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ notify_topic: topic }) });
      input.value = topic;
      const sel = $("modalBody").querySelector('[data-set="notify_when"]');
      if (sel) sel.disabled = false;
      status.textContent = "Saved ✓";
      status.className = "set-status bull-text small";
      notifyNote(`New topic name saved: <b class="topic-name">${esc(topic)}</b><br>
        On your phone, open the ntfy app, tap <b>+</b> and enter <b>${esc(topic)}</b> as the topic name, exactly as
        written (leave “Use another server” off). Then click <b>Send test</b> here.`, "bull");
    } catch (e) { notifyNote(esc(e.message), "bear"); }
    return;
  }
  b.disabled = true;
  notifyNote("Sending a test notification…", "muted");
  try {
    const r = await api("/api/notify/test", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ topic: input.value.trim() }) });
    const name = r.url.split("/").pop();
    notifyNote(`Test sent ✓ – ntfy received it. Not on your phone? In the ntfy app the subscription must be exactly
      <b>${esc(name)}</b> (capitals count), and notifications for ntfy must be allowed in the phone's settings.
      You can also open <a href="${safeUrl(r.url)}" target="_blank" rel="noopener noreferrer">${esc(r.url)}</a> on the phone: the test shows there too.`, "bull");
  } catch (e) {
    notifyNote(esc(e.message), "bear");
  } finally { b.disabled = false; }
});

/* ---------------- boot ---------------- */
/* The program can start work on its own (the start-up scan, the scheduled scan, timed quick updates),
   so the page keeps asking what's running: every 2 s while something is, every 10 s otherwise. */
let lastQuick = null, statusTimer = null, statusBusy = false;
async function watchStatus() {
  if (statusBusy) return;  // one checker at a time; the running one schedules the next
  statusBusy = true;
  clearTimeout(statusTimer);
  let delay = 10000;
  try {
    const st = await api("/api/status");
    if (st.scan.running && !scanPolling) pollScan();  // show the progress bar for any running scan
    const q = st.quick;
    renderQuick(q);
    if (lastQuick) {
      const newPrices = q.prices_at && q.prices_at !== lastQuick.prices_at;
      const finished = lastQuick.running && !q.running;
      if (newPrices || finished) await loadDashboard();
      if (finished && q.error && quickByUser) showError(`Quick update: ${q.error}`);
      if (finished) quickByUser = false;
    }
    lastQuick = q;
    if (st.scan.running || q.running) delay = 2000;
  } catch { /* server busy or restarting: try again shortly */ }
  finally {
    statusBusy = false;
    clearTimeout(statusTimer);  // exactly one pending check, even if kickStatus ran meanwhile
    statusTimer = setTimeout(watchStatus, delay);
  }
}
const kickStatus = () => { clearTimeout(statusTimer); statusTimer = setTimeout(watchStatus, 800); };

loadSettings().then(loadDashboard).then(() => {
  const s = state.dash?.scan;
  if (s && !s.running && s.finished_at && Date.now() - new Date(s.finished_at) < 15 * 60000 && s.status !== "idle") {
    renderScan(s);  // a scan that finished shortly before the page opened
    if (s.error) showError(`Scan failed: ${s.error}`);
  }
  watchStatus();
});
setInterval(loadDashboard, 5 * 60 * 1000); // refresh SPY quotes every 5 minutes
window.addEventListener("resize", () => {
  if (state.dash && document.querySelector(".tab.active").dataset.tab === "spy") renderPriceChart(false);
  if (state.hist) renderHistoryTab(state.hist);
});

/* ---------------- Ask AI chat ----------------
   A panel in the corner for asking the local model why the app scored something. Each question is
   sent with the conversation so far and the page you're on; the server adds a fresh snapshot of every
   score and the exact rules behind it. The answer streams in as it's written. */
const CHAT_KEY = "askAiChat";
const PAGE_NAMES = { dashboard: "Dashboard", spy: "SPY Analysis", markets: "Markets", calendar: "Calendar", history: "Score History", learning: "Learning" };
const chat = { messages: [], busy: false, abort: null };
try { chat.messages = JSON.parse(localStorage.getItem(CHAT_KEY) || "[]").slice(-30); } catch { chat.messages = []; }
const currentPage = () => document.querySelector(".tab.active")?.dataset.tab || "dashboard";
const saveChat = () => localStorage.setItem(CHAT_KEY, JSON.stringify(chat.messages.slice(-30)));

function chatMd(text) {  // safe markdown for answers: paragraphs, bullets, numbered lists, headings, bold, italics
  const inline = (s) => s.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/(^|[\s(])[*_]([^*_\n]+?)[*_](?=[\s).,;:!?]|$)/g, "$1<em>$2</em>")
    .replace(/`([^`]+)`/g, "<code>$1</code>");
  const out = [];
  let listTag = null;
  const close = () => { if (listTag) { out.push(`</${listTag}>`); listTag = null; } };
  for (const raw of esc(text).split("\n")) {
    const line = raw.trimEnd();
    const bullet = line.match(/^\s*[-*•]\s+(.*)/), num = line.match(/^\s*\d+[.)]\s+(.*)/), head = line.match(/^#{1,6}\s+(.*)/);
    if (bullet || num) {
      const tag = bullet ? "ul" : "ol";
      if (listTag !== tag) { close(); out.push(`<${tag}>`); listTag = tag; }
      out.push(`<li>${inline((bullet || num)[1])}</li>`);
    } else if (head) { close(); out.push(`<p class="chat-h">${inline(head[1])}</p>`); }
    else if (!line.trim()) close();
    else { close(); out.push(`<p>${inline(line)}</p>`); }
  }
  close();
  return out.join("");
}

function chatSuggestions() {
  const t = state.dash?.technicals, page = currentPage();
  const s = [];
  if (page === "spy" && t) {
    const big = [...t.components].sort((a, b) => Math.abs(b.score) - Math.abs(a.score))[0];
    if (big) s.push(`Why is ${big.name} at ${signed(big.score)}?`);
    s.push("What would need to change for the technical score to turn bullish?");
    s.push("Which support and resistance levels matter most today?");
  } else if (page === "history") {
    s.push("How accurate have the predictions been, and is it improving?");
    s.push("Which days did the forecast miss most, and why?");
  } else if (page === "learning") {
    s.push("What has the learning changed so far, and why?");
    s.push("Which inputs have actually predicted SPY best?");
  } else if (page === "markets") {
    s.push("What do the futures and world markets say about today's open?");
    s.push("What does the options positioning mean for how SPY may move today?");
    s.push("Are options cheap or expensive right now?");
  } else if (page === "calendar") {
    s.push("Which upcoming events could move SPY the most?");
  } else {
    s.push(`Why is the overall day score ${state.dash ? signed(state.dash.overall.score) : ""}?`);
    const cats = state.dash?.brief?.categories || [];
    const big = [...cats].sort((a, b) => Math.abs(b.score) - Math.abs(a.score))[0];
    if (big) s.push(`Why did you score ${big.name} ${signed(big.score)}?`);
    s.push("Do the news and the chart agree today?");
  }
  return s;
}

function renderChat() {
  const log = $("chatLog");
  $("chatSub").textContent = `Ollama · sees your ${PAGE_NAMES[currentPage()]} page`;
  if (!chat.messages.length) {
    log.innerHTML = `<div class="chat-empty">
      <p>Ask why the app scored something – a news category, a chart part, the day score or a past prediction.
      The AI sees every score on screen and the exact rules behind the chart numbers.</p>
      <div class="chat-suggest">${chatSuggestions().map((q) => `<button type="button" data-q="${esc(q)}">${esc(q)}</button>`).join("")}</div></div>`;
    return;
  }
  log.innerHTML = chat.messages.map((m, i) => {
    if (m.role === "user") return `<div class="msg user">${esc(m.content).replace(/\n/g, "<br>")}</div>`;
    const last = i === chat.messages.length - 1;
    const body = m.content ? chatMd(m.content) : "";
    const status = m.error ? `<div class="msg-error">${esc(m.error)}</div>`
      : last && chat.busy && !m.content ? `<div class="typing">${m.thinking ? "Thinking it through" : "Reading the scores"}<span>.</span><span>.</span><span>.</span></div>` : "";
    return `<div class="msg ai">${body}${status}</div>`;
  }).join("");
  log.scrollTop = log.scrollHeight;
}

function setChatBusy(busy) {
  chat.busy = busy;
  $("chatSend").textContent = busy ? "Stop" : "Send";
  $("chatSend").classList.toggle("stop", busy);
}

function openChat(question) {
  $("chatPanel").hidden = false;
  $("chatFab").classList.add("open");
  if (!$("modal").hidden) closeModal();
  renderChat();
  if (question) askAi(question);
  else $("chatInput").focus();
}
function closeChat() { $("chatPanel").hidden = true; $("chatFab").classList.remove("open"); }

async function askAi(question) {
  question = question.trim();
  if (!question || chat.busy) return;
  chat.messages.push({ role: "user", content: question });
  const answer = { role: "assistant", content: "" };
  chat.messages.push(answer);
  setChatBusy(true);
  renderChat();
  chat.abort = new AbortController();
  try {
    const r = await fetch("/api/chat", {
      method: "POST", headers: { "Content-Type": "application/json" }, signal: chat.abort.signal,
      body: JSON.stringify({ page: currentPage(), chart: currentPage() === "dashboard" ? dashSpan : chartSpan,
        messages: chat.messages.slice(0, -1).filter((m) => m.content && !m.error).slice(-12)
          .map(({ role, content }) => ({ role, content })) }),
    });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = "", lastDraw = 0;
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let nl;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl); buf = buf.slice(nl + 1);
        if (!line.trim()) continue;
        const ev = JSON.parse(line);
        if (ev.type === "thinking") answer.thinking = true;
        else if (ev.type === "text") answer.content += ev.text;
        else if (ev.type === "error") answer.error = ev.message;
      }
      if (Date.now() - lastDraw > 60) { renderChat(); lastDraw = Date.now(); }
    }
    if (!answer.content && !answer.error) answer.error = "No answer came back. Try asking again.";
  } catch (e) {
    if (e.name === "AbortError") { if (!answer.content) answer.error = "Stopped."; else answer.content += " …"; }
    else answer.error = `Couldn't reach the app: ${e.message}`;
  } finally {
    delete answer.thinking;
    chat.abort = null;
    setChatBusy(false);
    saveChat();
    renderChat();
  }
}

$("chatFab").onclick = () => ($("chatPanel").hidden ? openChat() : closeChat());
$("chatClose").onclick = closeChat;
$("chatNew").onclick = () => { if (chat.abort) chat.abort.abort(); chat.messages = []; saveChat(); renderChat(); $("chatInput").focus(); };
$("chatForm").addEventListener("submit", (ev) => {
  ev.preventDefault();
  if (chat.busy) { chat.abort?.abort(); return; }
  const q = $("chatInput").value;
  $("chatInput").value = ""; $("chatInput").style.height = "";
  askAi(q);
});
$("chatInput").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); $("chatForm").requestSubmit(); }
});
$("chatInput").addEventListener("input", () => {
  const el = $("chatInput"); el.style.height = ""; el.style.height = `${Math.min(el.scrollHeight, 120)}px`;
});
$("chatLog").addEventListener("click", (ev) => { const b = ev.target.closest("[data-q]"); if (b) askAi(b.dataset.q); });
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && !$("chatPanel").hidden && $("modal").hidden) closeChat(); });
// "Ask AI why" buttons anywhere on the page carry their question in data-ask.
document.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-ask]");
  if (!b) return;
  ev.stopPropagation();
  openChat(b.dataset.ask);
}, true);
document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => { if (!$("chatPanel").hidden && !chat.messages.length) renderChat(); }));
