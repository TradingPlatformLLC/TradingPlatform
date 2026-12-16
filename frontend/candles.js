"use strict";
/* Candlestick chart (plain SVG) for the SPY page.

   candleChart(el, rows, opts)
     rows: [{o, h, l, c, v, ...overlay keys}] oldest first
     opts.type       "candles" | "line"
     opts.overlays   [{key, label, color, width, dash}]        lines drawn over the price
     opts.band       {upper, lower, color} | null               shaded band (Bollinger)
     opts.levels     [{value, label, color, dash}]              horizontal lines; ones far outside the
                                                                 candles are shown as arrows at the edge
     opts.volume     true to draw a volume pane underneath
     opts.shade      row => bool, shade those bars (pre-market / after-hours)
     opts.separators [index]  dotted vertical lines (between days)
     opts.xTicks     rows => [{i, text}]
     opts.tipTitle   row => string
   Uses the app's esc/fmt/showTip/hideTip helpers. */
const UP = "#16b84a", DOWN = "#eb6263";

function candleChart(el, rows, opts = {}) {
  const { type = "candles", overlays = [], band = null, levels = [], volume = false, shade = null,
    separators = [], xTicks = () => [], tipTitle = () => "" } = opts;
  const W = el.clientWidth || 700, H = el.clientHeight || 380;
  if (!rows.length) { el.innerHTML = "<div class='muted small' style='padding:40px 0'>No data yet.</div>"; return; }
  const m = { l: 6, r: 62, t: 10, b: 24 };
  const volH = volume ? Math.round((H - m.t - m.b) * 0.18) : 0;
  const gap = volume ? 8 : 0;
  const priceBottom = H - m.b - volH - gap;
  const plotW = W - m.l - m.r, n = rows.length, slot = plotW / n;
  const x = (i) => m.l + (i + 0.5) * slot;

  // ---- price range: candles + visible overlays; nearby levels widen it, far ones become edge arrows
  let lo = Infinity, hi = -Infinity;
  const take = (v) => { if (v != null && Number.isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); } };
  rows.forEach((r) => { take(type === "candles" ? r.l : r.c); take(type === "candles" ? r.h : r.c); });
  const cLo = lo, cHi = hi, span = Math.max(cHi - cLo, cHi * 0.002);
  rows.forEach((r) => {
    overlays.forEach((o) => { const v = r[o.key]; if (v != null && v > cLo - span * 0.6 && v < cHi + span * 0.6) take(v); });
    if (band) [r[band.upper], r[band.lower]].forEach((v) => { if (v != null && v > cLo - span * 0.6 && v < cHi + span * 0.6) take(v); });
  });
  const near = levels.filter((lv) => lv.value != null && lv.value >= cLo - span * 0.35 && lv.value <= cHi + span * 0.35);
  near.forEach((lv) => take(lv.value));
  const pad = (hi - lo) * 0.05 || 1;
  lo -= pad; hi += pad;
  const y = (v) => m.t + (1 - (v - lo) / (hi - lo)) * (priceBottom - m.t);
  const dec = hi - lo < 4 ? 2 : hi - lo < 25 ? 1 : 0;

  // ---- grid + right axis
  const grid = [];
  for (let k = 0; k <= 5; k++) {
    const v = lo + (k / 5) * (hi - lo);
    grid.push(`<line x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}"/>`,
      `<text x="${W - m.r + 6}" y="${y(v) + 4}" text-anchor="start">${v.toFixed(dec)}</text>`);
  }
  const xl = xTicks(rows).map(({ i, text }) => {
    const anchor = x(i) < m.l + 24 ? "start" : x(i) > W - m.r - 24 ? "end" : "middle";
    return `<text x="${x(i)}" y="${H - 6}" text-anchor="${anchor}">${esc(text)}</text>`;
  }).join("");

  // ---- shading and separators
  let shades = "";
  if (shade) {
    let start = null;
    rows.forEach((r, i) => {
      const on = shade(r);
      if (on && start === null) start = i;
      if ((!on || i === n - 1) && start !== null) {
        const end = on ? i : i - 1;
        shades += `<rect class="ext-shade" x="${m.l + start * slot}" y="${m.t}" width="${(end - start + 1) * slot}" height="${H - m.b - m.t}"/>`;
        start = null;
      }
    });
  }
  const seps = separators.map((i) => `<line class="day-sep" x1="${m.l + i * slot}" x2="${m.l + i * slot}" y1="${m.t}" y2="${H - m.b}"/>`).join("");

  // ---- Bollinger band fill
  let bandSvg = "";
  if (band) {
    const pts = rows.map((r, i) => (r[band.upper] != null && r[band.lower] != null ? i : null)).filter((i) => i !== null);
    if (pts.length > 1) {
      const top = pts.map((i) => `${x(i).toFixed(1)},${y(rows[i][band.upper]).toFixed(1)}`);
      const bot = pts.slice().reverse().map((i) => `${x(i).toFixed(1)},${y(rows[i][band.lower]).toFixed(1)}`);
      bandSvg = `<polygon points="${top.concat(bot).join(" ")}" fill="${band.color}" fill-opacity=".08" stroke="none"/>` +
        [band.upper, band.lower].map((k) => `<path d="${pathFor(rows, k, x, y)}" fill="none" stroke="${band.color}" stroke-width="1" stroke-opacity=".7"/>`).join("");
    }
  }

  // ---- candles or line
  let price = "";
  if (type === "candles") {
    const bw = Math.max(1, Math.min(14, slot * 0.68));
    price = rows.map((r, i) => {
      if (r.o == null || r.c == null) return "";
      const col = r.c >= r.o ? UP : DOWN, cx = x(i);
      const top = y(Math.max(r.o, r.c)), bodyH = Math.max(1, Math.abs(y(r.o) - y(r.c)));
      return `<line x1="${cx}" x2="${cx}" y1="${y(r.h)}" y2="${y(r.l)}" stroke="${col}" stroke-width="1"/>` +
        `<rect x="${cx - bw / 2}" y="${top}" width="${bw}" height="${bodyH}" fill="${col}"/>`;
    }).join("");
  } else {
    const last = rows[n - 1].c, first = rows[0].o ?? rows[0].c;
    price = `<path d="${pathFor(rows, "c", x, y)}" fill="none" stroke="${last >= first ? UP : DOWN}" stroke-width="1.8" stroke-linejoin="round"/>`;
  }
  const lines = overlays.map((o) => `<path d="${pathFor(rows, o.key, x, y)}" fill="none" stroke="${o.color}"
    stroke-width="${o.width || 1.3}" ${o.dash ? `stroke-dasharray="${o.dash}"` : ""} stroke-linejoin="round"/>`).join("");

  // ---- volume pane
  let vol = "";
  if (volume) {
    const vmax = Math.max(...rows.map((r) => r.v || 0)) || 1, vb = H - m.b, bw = Math.max(1, Math.min(14, slot * 0.68));
    vol = `<line x1="${m.l}" x2="${W - m.r}" y1="${vb}" y2="${vb}" stroke="#2a2a2a"/>` + rows.map((r, i) => {
      const h = ((r.v || 0) / vmax) * volH;
      return `<rect x="${x(i) - bw / 2}" y="${vb - h}" width="${bw}" height="${h}" fill="${(r.c ?? 0) >= (r.o ?? 0) ? UP : DOWN}" fill-opacity=".4"/>`;
    }).join("") + `<text class="vol-label" x="${m.l + 4}" y="${vb - volH + 10}">Volume</text>`;
  }

  // ---- levels: lines with a label on the right edge; far ones as arrows at the top/bottom
  const placed = [];
  const levelSvg = near.map((lv) => {
    // Put the label just above its line; if another label is there, try the nearest free spot
    // above or below, staying inside the price area.
    const base = y(lv.value) - 3, topY = m.t + 9, botY = priceBottom - 2;
    let ly = base;
    for (let k = 1; k < 40 && (placed.some((q) => Math.abs(q - ly) < 11) || ly < topY || ly > botY); k++) {
      const step = Math.ceil(k / 2) * 11 * (k % 2 ? -1 : 1);
      ly = base + step;
    }
    ly = Math.min(botY, Math.max(topY, ly));
    placed.push(ly);
    return `<line x1="${m.l}" x2="${W - m.r}" y1="${y(lv.value)}" y2="${y(lv.value)}" stroke="${lv.color}" stroke-width="1"
        ${lv.dash ? `stroke-dasharray="${lv.dash}"` : ""} stroke-opacity=".85"/>
      <text class="level-label" x="${W - m.r - 4}" y="${ly}" text-anchor="end" fill="${lv.color}">${esc(lv.label)} ${fmt(lv.value, 2)}</text>`;
  }).join("");
  const far = levels.filter((lv) => lv.value != null && !near.includes(lv));
  const above = far.filter((lv) => lv.value > hi).sort((a, b) => a.value - b.value);
  const below = far.filter((lv) => lv.value < lo).sort((a, b) => b.value - a.value);
  const edge = above.map((lv, k) => `<text class="level-label" x="${m.l + 4}" y="${m.t + 11 + k * 12}" fill="${lv.color}">▲ ${esc(lv.label)} ${fmt(lv.value, 2)}</text>`).join("")
    + below.map((lv, k) => `<text class="level-label" x="${m.l + 4}" y="${priceBottom - 4 - k * 12}" fill="${lv.color}">▼ ${esc(lv.label)} ${fmt(lv.value, 2)}</text>`).join("");

  // ---- last price tag on the axis
  const lastC = rows[n - 1].c, tagCol = lastC >= (rows[n - 1].o ?? lastC) ? UP : DOWN;
  const tag = lastC == null ? "" : `<rect x="${W - m.r + 1}" y="${y(lastC) - 8}" width="${m.r - 2}" height="16" rx="3" fill="${tagCol}"/>
    <text class="price-tag" x="${W - m.r + 6}" y="${y(lastC) + 4}">${fmt(lastC, 2)}</text>`;

  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="SPY ${type === "candles" ? "candlestick" : "line"} chart">
    ${shades}<g class="grid axis">${grid.join("")}${xl}</g>${seps}${bandSvg}${vol}${levelSvg}${price}${lines}${edge}${tag}
    <line class="xhair" y1="${m.t}" y2="${H - m.b}" stroke="#777" stroke-width="1" stroke-dasharray="3 3" visibility="hidden"/>
    <line class="yhair" x1="${m.l}" x2="${W - m.r}" stroke="#777" stroke-width="1" stroke-dasharray="3 3" visibility="hidden"/>
    <g class="yhair-tag" visibility="hidden"><rect x="${W - m.r + 1}" width="${m.r - 2}" height="16" rx="3" fill="#444"/><text class="price-tag" x="${W - m.r + 6}"></text></g>
    <rect class="hit" x="${m.l}" y="${m.t}" width="${plotW}" height="${H - m.t - m.b}" fill="transparent"/></svg>`;

  const svg = el.querySelector("svg"), xh = svg.querySelector(".xhair"), yh = svg.querySelector(".yhair");
  const yt = svg.querySelector(".yhair-tag");
  const hit = svg.querySelector("rect.hit");
  hit.addEventListener("mousemove", (ev) => {
    const box = svg.getBoundingClientRect();
    const px = ((ev.clientX - box.left) / box.width) * W, py = ((ev.clientY - box.top) / box.height) * H;
    const i = Math.max(0, Math.min(n - 1, Math.floor((px - m.l) / slot)));
    const r = rows[i];
    xh.setAttribute("x1", x(i)); xh.setAttribute("x2", x(i)); xh.setAttribute("visibility", "visible");
    if (py <= priceBottom) {
      yh.setAttribute("y1", py); yh.setAttribute("y2", py); yh.setAttribute("visibility", "visible");
      const v = lo + (1 - (py - m.t) / (priceBottom - m.t)) * (hi - lo);
      yt.querySelector("rect").setAttribute("y", py - 8);
      const t = yt.querySelector("text"); t.setAttribute("y", py + 4); t.textContent = v.toFixed(2);
      yt.setAttribute("visibility", "visible");
    } else { yh.setAttribute("visibility", "hidden"); yt.setAttribute("visibility", "hidden"); }
    const prev = i > 0 ? rows[i - 1].c : null;
    const chgTxt = prev ? (() => { const p = (r.c / prev - 1) * 100; return `<span class="${p >= 0 ? "bull-text" : "bear-text"}">${p >= 0 ? "+" : ""}${p.toFixed(2)}%</span>`; })() : "";
    const ov = overlays.filter((o) => r[o.key] != null).map((o) =>
      `<div class="row"><span><i style="display:inline-block;width:10px;height:2px;background:${o.color};vertical-align:middle;margin-right:6px"></i>${esc(o.label)}</span><span>${fmt(r[o.key], 2)}</span></div>`).join("");
    const bb = band && r[band.upper] != null ? `<div class="row"><span>Bollinger</span><span>${fmt(r[band.lower], 2)} – ${fmt(r[band.upper], 2)}</span></div>` : "";
    showTip(`<strong>${esc(tipTitle(r))}</strong>
      <div class="ohlc"><span>O ${fmt(r.o, 2)}</span><span>H ${fmt(r.h, 2)}</span><span>L ${fmt(r.l, 2)}</span><span>C ${fmt(r.c, 2)}</span></div>
      <div class="row"><span>Change</span><span>${chgTxt || "–"}</span></div>
      ${r.v ? `<div class="row"><span>Volume</span><span>${Number(r.v).toLocaleString("en-US")}</span></div>` : ""}${ov}${bb}`,
      ev.clientX, ev.clientY);
  });
  hit.addEventListener("mouseleave", () => {
    [xh, yh, yt].forEach((e) => e.setAttribute("visibility", "hidden"));
    hideTip();
  });
}

function pathFor(rows, key, x, y) {
  let d = "", pen = false;
  rows.forEach((r, i) => {
    const v = r[key];
    if (v == null) { pen = false; return; }
    d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`; pen = true;
  });
  return d;
}
