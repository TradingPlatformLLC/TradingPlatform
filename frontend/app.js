"use strict";

const $ = (id) => document.getElementById(id);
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
const list = (el, items) => { el.innerHTML = (items || []).map((i) => `<li>${esc(i)}</li>`).join("") || "<li class='muted'>—</li>"; };
async function api(path, opts) {
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
}

/* ---------------- tabs ---------------- */
document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x === b));
  document.querySelectorAll(".tabpane").forEach((p) => p.classList.toggle("active", p.id === `tab-${b.dataset.tab}`));
  if (b.dataset.tab === "spy" && state.dash) renderSpy(state.dash.technicals);
  if (b.dataset.tab === "calendar") loadCalendar();
}));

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
  } catch (e) {
    showError(`Could not load dashboard: ${e.message}`);
  }
}

function setScore(el, s) {
  el.textContent = signed(s);
  el.className = el.className.replace(/\b(bull|bear|neutral)-text\b/g, "").trim() + ` ${tone(s)}-text`;
}

function renderDashboard(d) {
  const o = d.overall, t = d.technicals, b = d.bias;
  $("asOf").textContent = `As of ${new Date(d.as_of).toLocaleString()} · ${d.market_open_today ? "Market open today" : "Market closed today"} · AI: ${d.model}`;
  $("modeBadge").hidden = !d.demo_mode;

  setScore($("overallScore"), o.score);
  $("overallLabel").textContent = `${o.label} day`;
  $("overallLabel").className = `verdict-label ${tone(o.score)}-text`;
  $("verdictCard").className = `card verdict ${tone(o.score) === "neutral" ? "" : tone(o.score)}`;
  $("overallWeights").textContent = `News ${Math.round(o.weights.news * 100)}% · Technicals ${Math.round(o.weights.technicals * 100)}%`;
  $("gaugeMarker").style.left = `${(o.score + 100) / 2}%`;
  $("alignment").className = `alignment ${o.alignment.status}`;
  $("alignment").textContent = o.alignment.text;

  setScore($("newsScore"), o.news_score);
  $("newsLabel").textContent = labelFor(o.news_score);
  $("briefAge").textContent = d.brief
    ? `Scanned ${new Date(d.brief.generated_at).toLocaleString()}${d.brief_stale ? " · STALE – run a new scan" : ""}`
    : "No scan yet – click “Run morning scan”";
  setScore($("techScore"), o.technical_score);
  $("techLabel").textContent = `${t.label} · ${t.trend}`;
  $("spyQuote").innerHTML = `SPY <strong>${fmt(t.price, 2)}</strong> <span class="${t.change_pct >= 0 ? "bull-text" : "bear-text"}">${t.change_pct >= 0 ? "+" : ""}${fmt(t.change_pct, 2)}%</span>${t.data_source === "demo" ? " · sample data" : ""}`;

  $("biasText").textContent = b.bias;
  $("biasText").className = `${tone(o.score)}-text`;
  $("biasConf").textContent = `Confidence ${b.confidence}%`;
  $("biasIdea").textContent = b.idea;
  const em = b.expected_move;
  $("expMove").innerHTML = em
    ? `Expected move today: <strong>±$${fmt(em.daily, 2)}</strong> (${fmt(em.daily_range[0], 2)} – ${fmt(em.daily_range[1], 2)}) · week ±$${fmt(em.weekly, 2)}`
    : "";
  list($("biasCautions"), b.cautions);
  if (!b.cautions.length) $("biasCautions").innerHTML = "";
  $("biasDisclaimer").textContent = b.disclaimer;

  const br = d.brief;
  $("summary").innerHTML = br ? md(br.summary) : "<p class='muted'>Run the morning scan to collect today's news and have your local Ollama model score it and write a briefing.</p>";
  list($("takeaways"), br?.key_takeaways);
  list($("watchToday"), br?.watch_today);
  list($("risks"), br?.risks);

  renderEvents($("eventsToday"), d.events_today, false, "No scheduled events today.");
  renderEvents($("upcoming"), d.upcoming_high_impact, true, "Nothing high-impact in the next 14 days (refresh the calendar).");
  renderHistory(d.history);
  renderCategories(br?.categories || []);
}

function renderEvents(el, events, withDate, empty) {
  el.innerHTML = (events || []).map((e) => `
    <li class="clickable" ${evAttr(e)}><span class="when">${withDate ? esc(shortDate(e.date)) + "<br>" : ""}${esc(e.time_et || "")}</span>
      <span class="imp ${esc(e.importance)}">${esc(e.importance)}</span>
      <span>${esc(e.title)}${e.notes ? `<div class="muted small">${esc(e.notes)}</div>` : ""}</span></li>`).join("")
    || `<li class="muted">${esc(empty)}</li>`;
}
const shortDate = (iso) => new Date(iso + "T12:00:00").toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });

function renderCategories(cats) {
  const el = $("categories");
  if (!cats.length) { el.innerHTML = "<div class='muted'>No category scores yet.</div>"; return; }
  el.innerHTML = cats.map((c) => {
    const w = Math.abs(c.score) / 2;
    const srcs = (c.sources || []).map((s) => `<a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.title)}</a>`).join("");
    return `<div class="card cat" tabindex="0">
      <div class="cat-head"><span class="cat-name">${esc(c.name)}</span>
        <span class="cat-score ${tone(c.score)}-text">${signed(c.score)}</span></div>
      <div class="div-bar" title="${signed(c.score)} on a -100..+100 scale"><div class="mid"></div>
        <div class="fill ${c.score >= 0 ? "pos" : "neg"}" style="width:${w}%"></div></div>
      <div class="cat-meta"><span>${labelFor(c.score)}</span><span>Confidence ${Math.round(c.confidence * 100)}%</span></div>
      <div class="cat-headline">${esc(c.headline)}</div>
      <div class="cat-detail">
        <p>${esc(c.rationale)}</p>
        ${c.key_events?.length ? `<ul>${c.key_events.map((k) => `<li>${esc(k)}</li>`).join("")}</ul>` : ""}
        ${srcs ? `<h4>Sources</h4><div class="sources">${srcs}</div>` : ""}
      </div></div>`;
  }).join("");
  el.querySelectorAll(".cat").forEach((c) => {
    const toggle = (ev) => { if (ev.target.tagName !== "A") c.classList.toggle("open"); };
    c.addEventListener("click", toggle);
    c.addEventListener("keydown", (ev) => { if (ev.key === "Enter") toggle(ev); });
  });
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
function lineChart(el, rows, series, { zeroLine = false, yDomain = null, valueFmt = (v) => fmt(v, 2) } = {}) {
  const W = el.clientWidth || 600, H = el.clientHeight || 300;
  const m = { l: 48, r: 12, t: 8, b: 24 };
  if (!rows.length) { el.innerHTML = "<div class='muted small'>No data yet.</div>"; return; }
  const vals = rows.flatMap((r) => series.map((s) => r[s.key])).filter((v) => v !== null && v !== undefined);
  let [lo, hi] = yDomain || [Math.min(...vals), Math.max(...vals)];
  if (!yDomain) { const pad = (hi - lo) * 0.06 || 1; lo -= pad; hi += pad; }
  const x = (i) => m.l + (rows.length === 1 ? (W - m.l - m.r) / 2 : (i / (rows.length - 1)) * (W - m.l - m.r));
  const y = (v) => m.t + (1 - (v - lo) / (hi - lo)) * (H - m.t - m.b);
  const ticks = 4, grid = [];
  for (let i = 0; i <= ticks; i++) {
    const v = lo + (i / ticks) * (hi - lo);
    grid.push(`<line x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}"/>`);
    grid.push(`<text x="${m.l - 6}" y="${y(v) + 4}" text-anchor="end">${Math.round(v)}</text>`);
  }
  const xl = [0, Math.floor(rows.length / 2), rows.length - 1].filter((v, i, a) => a.indexOf(v) === i)
    .map((i) => `<text x="${x(i)}" y="${H - 6}" text-anchor="middle">${esc(rows[i].date.slice(5))}</text>`).join("");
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
    <g class="grid axis">${grid.join("")}${xl}</g>${zero}${paths}
    <line class="xhair" y1="${m.t}" y2="${H - m.b}" stroke="#777" stroke-width="1" visibility="hidden"/>
    <g class="dots"></g>
    <rect x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}" fill="transparent"/></svg>`;
  const svg = el.querySelector("svg"), xh = svg.querySelector(".xhair"), dots = svg.querySelector(".dots");
  const hit = svg.querySelector("rect");
  hit.addEventListener("mousemove", (ev) => {
    const box = svg.getBoundingClientRect();
    const px = ((ev.clientX - box.left) / box.width) * W;
    const i = Math.max(0, Math.min(rows.length - 1, Math.round(((px - m.l) / (W - m.l - m.r)) * (rows.length - 1))));
    const r = rows[i];
    xh.setAttribute("x1", x(i)); xh.setAttribute("x2", x(i)); xh.setAttribute("visibility", "visible");
    dots.innerHTML = series.filter((s) => r[s.key] != null).map((s) =>
      `<circle cx="${x(i)}" cy="${y(r[s.key])}" r="4" fill="${s.color}" stroke="#191919" stroke-width="2"/>`).join("");
    showTip(`<strong>${esc(r.date)}</strong>` + series.map((s) =>
      `<div class="row"><span><i style="display:inline-block;width:10px;height:2px;background:${s.color};vertical-align:middle;margin-right:6px"></i>${esc(s.label)}</span><span>${r[s.key] == null ? "–" : valueFmt(r[s.key])}</span></div>`).join(""),
      ev.clientX, ev.clientY);
  });
  hit.addEventListener("mouseleave", () => { xh.setAttribute("visibility", "hidden"); dots.innerHTML = ""; hideTip(); });
}

function renderHistory(hist) {
  lineChart($("historyChart"), hist || [], [
    { key: "overall", label: "Overall", color: "#efefef", width: 2 },
    { key: "news", label: "News", color: "#338ced", width: 1.5 },
    { key: "technical", label: "Technicals", color: "#e76624", width: 1.5 },
  ], { zeroLine: true, yDomain: [-100, 100], valueFmt: (v) => signed(v) });
  if (!hist || !hist.length) $("historyChart").innerHTML = "<div class='muted small'>Builds up as you run a scan each day.</div>";
}

/* ---------------- SPY tab ---------------- */
function renderSpy(t) {
  $("dataSource").textContent = t.data_source === "demo" ? "(sample data – live download unavailable)" : `(${t.data_source})`;
  const series = [
    { key: "close", label: "SPY close", color: "#efefef", width: 2 },
    { key: "sma20", label: "SMA 20", color: "#338ced", width: 1.5 },
    { key: "sma50", label: "SMA 50", color: "#e76624", width: 1.5 },
    { key: "sma200", label: "SMA 200", color: "#9887ef", width: 1.5 },
  ];
  $("priceLegend").innerHTML = series.map((s) => `<span><i style="background:${s.color}"></i>${s.label}</span>`).join("");
  lineChart($("priceChart"), t.history, series);

  setScore($("techScore2"), t.score);
  $("trendText").textContent = `${t.label} · ${t.trend}`;
  $("components").innerHTML = t.components.map((c) => `
    <div class="comp"><div class="comp-head"><span>${esc(c.name)} <span class="muted small">(${Math.round(c.weight * 100)}%)</span></span>
      <strong class="${tone(c.score)}-text">${signed(c.score)}</strong></div>
      <div class="div-bar"><div class="mid"></div><div class="fill ${c.score >= 0 ? "pos" : "neg"}" style="width:${Math.abs(c.score) / 2}%"></div></div>
      <div class="comp-detail">${esc(c.detail)}</div></div>`).join("");

  $("signals").innerHTML = t.signals.map((s) =>
    `<li class="${esc(s.tone)}"><span class="tag ${s.tone === "bullish" ? "bull-text" : s.tone === "bearish" ? "bear-text" : "muted"}">${esc(s.tone)}</span>${esc(s.text)}</li>`).join("")
    || "<li class='muted'>No notable signals today.</li>";

  const L = t.levels, fp = L.floor_pivots;
  const rows = [
    ...L.resistances.slice(0, 3).reverse().map((r) => [`Resistance (${r.touches}×)`, r.price]),
    ["Price", t.price],
    ...L.supports.slice(0, 3).map((s) => [`Support (${s.touches}×)`, s.price]),
    ["Prior-day high / low", `${fmt(L.prior_day_high, 2)} / ${fmt(L.prior_day_low, 2)}`],
    ["Pivot · R1 · S1", `${fmt(fp.pivot, 2)} · ${fmt(fp.r1, 2)} · ${fmt(fp.s1, 2)}`],
    ["52-week high / low", `${fmt(L.high_52w, 2)} / ${fmt(L.low_52w, 2)}`],
  ];
  $("levels").innerHTML = rows.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${typeof v === "number" ? fmt(v, 2) : esc(v)}</td></tr>`).join("");
  const I = t.indicators;
  const ind = [["RSI (14)", fmt(I.rsi14)], ["MACD / signal", `${fmt(I.macd, 2)} / ${fmt(I.macd_signal, 2)}`],
    ["MACD histogram", fmt(I.macd_hist, 3)], ["EMA 9 / 21", `${fmt(I.ema9, 2)} / ${fmt(I.ema21, 2)}`],
    ["SMA 20 / 50 / 200", `${fmt(I.sma20, 2)} / ${fmt(I.sma50, 2)} / ${fmt(I.sma200, 2)}`],
    ["ATR (14)", fmt(I.atr14, 2)], ["VIX", I.vix == null ? "–" : `${fmt(I.vix, 2)} (${I.vix_change_pct >= 0 ? "+" : ""}${fmt(I.vix_change_pct)}%)`]];
  if (t.expected_move) ind.push(["Expected move (1 day)", `±${fmt(t.expected_move.daily, 2)}`]);
  $("indicators").innerHTML = ind.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join("");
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
    : c.refresh.running ? "Fetching earnings dates and economic releases…"
    : c.updated_at ? `Earnings & economic releases updated ${new Date(c.updated_at).toLocaleString()}` : "Earnings & economic releases not fetched yet – click Refresh";
  $("calRefresh").disabled = c.demo_mode || c.refresh.running;
  if (c.refresh.error) showError(`Calendar refresh failed: ${c.refresh.error}`);

  const byDate = {};
  c.events.forEach((e) => (byDate[e.date] = byDate[e.date] || []).push(e));
  const todayIso = isoLocal(new Date());
  const start = new Date(first); start.setDate(1 - first.getDay());
  let html = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map((d) => `<div class="cal-dow">${d}</div>`).join("");
  for (let i = 0; i < 42; i++) {
    const d = new Date(start); d.setDate(start.getDate() + i);
    const iso = isoLocal(d), evs = byDate[iso] || [];
    const closed = d.getDay() === 0 || d.getDay() === 6 || evs.some((e) => e.category === "holiday" && /closed/i.test(e.title));
    const shown = evs.length > 4 ? evs.slice(0, 3) : evs;
    html += `<div class="cal-cell ${d.getMonth() !== first.getMonth() ? "other" : ""} ${iso === todayIso ? "today" : ""} ${closed ? "closed" : ""}" data-date="${iso}" title="Click for this day's events">
      <div class="cal-day">${d.getDate()}</div>
      ${shown.map((e) => `<div class="cal-ev ${e.category === "holiday" ? "holiday" : esc(e.importance)}" ${evAttr(e)} title="${esc(`${e.time_et ? e.time_et + " – " : ""}${e.title} (click for details)`)}">${esc(e.title)}</div>`).join("")}
      ${evs.length > shown.length ? `<div class="cal-more">+${evs.length - shown.length} more</div>` : ""}
    </div>`;
  }
  $("calGrid").innerHTML = html;

  const monthEvents = c.events.filter((e) => e.date.startsWith(iso(first).slice(0, 7)));
  $("calList").innerHTML = `<tr><th>Date</th><th>Time (ET)</th><th>Event</th><th>Impact</th><th>Notes</th></tr>` +
    (monthEvents.map((e) => `<tr class="clickable" ${evAttr(e)}><td>${esc(shortDate(e.date))}</td><td>${esc(e.time_et || "")}</td><td>${esc(e.title)}</td>
      <td><span class="imp ${esc(e.importance)}">${esc(e.importance)}</span></td><td class="muted">${esc(e.notes || "")}</td></tr>`).join("")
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
      `<li><a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.title)}</a></li>`).join("")}</ul>`
      : `<div class="muted small">No headlines about this in the latest scan.</div>`}
    ${!specific && items.length ? `<div class="muted small">General ${esc(cat.name.toLowerCase())} headlines – none mention this event directly.</div>` : ""}`;
}

function openEvent(e) {
  const numbers = e.notes ? `<div class="numbers">${esc(e.notes)}</div>` : "";
  $("modalBody").innerHTML = `
    <div class="meta"><span class="imp ${esc(e.importance)}">${esc(IMPORTANCE_TEXT[e.importance] || e.importance)}</span>
      <span>${esc(new Date(e.date + "T12:00:00").toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric", year: "numeric" }))}</span>
      ${e.time_et ? `<span>· ${esc(e.time_et)}</span>` : ""}</div>
    <h3 id="modalTitle">${esc(e.title)}</h3>
    ${numbers}
    <h4>What it is and why it matters for SPY</h4>
    <p>${esc(e.about || "")}</p>
    ${relatedNews(e)}
    <h4>Links</h4>
    <div class="links">${(e.links || []).map((l) =>
      `<a href="${esc(l.url)}" target="_blank" rel="noopener noreferrer">${esc(l.title)}</a>`).join("")}</div>`;
  showModal();
}

function openDay(isoDate) {
  const evs = (state.cal?.events || []).filter((e) => e.date === isoDate);
  const nice = new Date(isoDate + "T12:00:00").toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric", year: "numeric" });
  $("modalBody").innerHTML = `<h3 id="modalTitle">${esc(nice)}</h3>` + (evs.length
    ? `<ul class="day-list">${evs.map((e) => `<li ${evAttr(e)}><span class="imp ${esc(e.importance)}">${esc(e.importance)}</span>
        ${e.time_et ? `<span class="muted small">${esc(e.time_et)}</span> ` : ""}${esc(e.title)}</li>`).join("")}</ul>
       <div class="muted small">Click an event for details and links.</div>`
    : `<p class="muted">No scheduled market events on this day.</p>`);
  showModal();
}

let lastFocus = null;
function showModal() {
  lastFocus = document.activeElement;
  $("modal").hidden = false;
  $("modalClose").focus();
}
function closeModal() {
  $("modal").hidden = true;
  if (lastFocus) lastFocus.focus();
}
$("modalClose").onclick = closeModal;
$("modal").addEventListener("click", (ev) => { if (ev.target === $("modal")) closeModal(); });
document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape" && !$("modal").hidden) closeModal();
  if (ev.key === "Enter" && ev.target.dataset?.ev) openEvent(evRegistry.get(ev.target.dataset.ev));
});
document.addEventListener("click", (ev) => {
  if (ev.target.closest("a")) return;
  const evEl = ev.target.closest("[data-ev]");
  if (evEl) { const e = evRegistry.get(evEl.dataset.ev); if (e) openEvent(e); return; }
  const cell = ev.target.closest(".cal-cell[data-date]");
  if (cell) openDay(cell.dataset.date);
});

/* ---------------- scan ---------------- */
function showError(msg) { $("errorBanner").textContent = msg; $("errorBanner").hidden = false; }

function renderScan(s) {
  $("scanBtn").disabled = s.running;
  $("scanBtn").textContent = s.running ? "Scanning…" : "Run morning scan";
  $("scanBar").hidden = !s.running;
  if (s.running) {
    $("scanFill").style.width = s.total ? `${(s.step / s.total) * 100}%` : "4%";
    $("scanMsg").textContent = `${s.message}${s.total ? ` (${s.step}/${s.total})` : ""}`;
  }
}

async function pollScan() {
  const s = await api("/api/scan");
  renderScan(s);
  if (s.running) { setTimeout(pollScan, 2500); return; }
  if (s.error) showError(`Scan failed: ${s.error}`);
  loadDashboard();
}

$("scanBtn").onclick = async () => {
  try {
    await api("/api/scan", { method: "POST" });
    renderScan({ running: true, step: 0, total: 0, message: "Starting scan" });
    setTimeout(pollScan, 1500);
  } catch (e) { showError(e.message); }
};

/* ---------------- boot ---------------- */
loadDashboard().then(() => { if (state.dash?.scan?.running) pollScan(); });
setInterval(loadDashboard, 5 * 60 * 1000); // refresh SPY quotes every 5 minutes
window.addEventListener("resize", () => { if (state.dash) { renderHistory(state.dash.history); renderSpy(state.dash.technicals); } });
