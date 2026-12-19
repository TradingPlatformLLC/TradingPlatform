"""Overnight futures and world markets, as numbers (Yahoo Finance, free).

Before the US open the market's mood is set overnight: S&P and Nasdaq futures, Tokyo and Hong Kong's
sessions, Europe's morning, oil, the dollar, Treasury yields. The news categories only see these
through headlines; this gives the AI (the Sentiment category, the daily summary and the close
forecast) and the dashboard the actual numbers.

Each reading is the latest price against that market's previous close (breadth._changes), cached for
5 minutes. Yields are shown as a change in basis points.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from .config import settings

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")

# symbol: (name, group, kind) – kind "yield" is quoted in percent, its change shown in basis points
MARKETS = {
    "ES=F": ("S&P 500 futures", "US futures", "price"),
    "NQ=F": ("Nasdaq 100 futures", "US futures", "price"),
    "RTY=F": ("Russell 2000 futures", "US futures", "price"),
    "^N225": ("Nikkei 225 (Tokyo)", "Asia", "price"),
    "^HSI": ("Hang Seng (Hong Kong)", "Asia", "price"),
    "^GDAXI": ("DAX (Germany)", "Europe", "price"),
    "^STOXX50E": ("Euro Stoxx 50", "Europe", "price"),
    "^FTSE": ("FTSE 100 (London)", "Europe", "price"),
    "CL=F": ("Crude oil (WTI)", "Commodities & dollar", "price"),
    "GC=F": ("Gold", "Commodities & dollar", "price"),
    "DX-Y.NYB": ("US dollar index", "Commodities & dollar", "price"),
    "^TNX": ("10-year Treasury yield", "Rates", "yield"),
    "BTC-USD": ("Bitcoin", "Risk appetite", "price"),
}
CACHE_SECONDS = 300
_cache: dict = {}


def _demo() -> dict:
    ch = {"ES=F": 0.32, "NQ=F": 0.48, "RTY=F": 0.12, "^N225": 0.85, "^HSI": -0.41, "^GDAXI": 0.27,
          "^STOXX50E": 0.21, "^FTSE": -0.05, "CL=F": 1.4, "GC=F": -0.3, "DX-Y.NYB": -0.15, "^TNX": -0.6, "BTC-USD": 2.1}
    px = {"ES=F": 6851.25, "NQ=F": 25412.5, "RTY=F": 2534.8, "^N225": 50120.3, "^HSI": 25810.4, "^GDAXI": 24310.9,
          "^STOXX50E": 5712.4, "^FTSE": 9802.1, "CL=F": 61.85, "GC=F": 4310.2, "DX-Y.NYB": 98.42, "^TNX": 4.12,
          "BTC-USD": 92450.0}
    now = datetime.now(ET).isoformat()
    return {"markets": [_row(s, {"price": px[s], "change_pct": ch[s], "prev_close": round(px[s] / (1 + ch[s] / 100), 3),
                                 "time": now}) for s in MARKETS],
            "fetched_at": now, "source": "demo"}


def _row(sym: str, q: dict) -> dict:
    name, group, kind = MARKETS[sym]
    row = {"symbol": sym, "name": name, "group": group, "kind": kind, "price": q["price"],
           "prev_close": q["prev_close"], "change_pct": q["change_pct"], "time": q.get("time")}
    if kind == "yield":
        row["change_bp"] = round((q["price"] - q["prev_close"]) * 100, 1)
    return row


def fetch(force: bool = False) -> dict:
    """{"markets": [rows in MARKETS order], "fetched_at", "source"}, or {} when nothing came back."""
    if settings.demo_mode:
        return _demo()
    hit = _cache.get("data")
    if hit and not force and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    from .breadth import _changes

    try:
        ch = _changes(list(MARKETS))
    except Exception as exc:
        log.warning("world markets download failed: %s", exc)
        return hit[1] if hit else {}
    if not ch:
        return hit[1] if hit else {}
    data = {"markets": [_row(s, ch[s]) for s in MARKETS if s in ch],
            "fetched_at": datetime.now(ET).isoformat(), "source": "live"}
    _cache["data"] = (time.time(), data)
    return data


def _fmt(r: dict) -> str:
    if r["kind"] == "yield":
        return f"{r['name']} {r['price']:.2f}% ({r['change_bp']:+.0f} bp)"
    return f"{r['name']} {r['change_pct']:+.2f}%"


def summary_lines(data: dict | None) -> list[str]:
    """The readings for an AI prompt, grouped: 'US futures: S&P 500 futures +0.32%, ...'."""
    rows = (data or {}).get("markets") or []
    if not rows:
        return []
    groups: dict[str, list[str]] = {}
    for r in rows:
        groups.setdefault(r["group"], []).append(_fmt(r))
    return ["Overnight futures and world markets (latest vs each market's previous close):"] + \
        [f"- {g}: {', '.join(v)}" for g, v in groups.items()]


def futures_line(data: dict | None) -> str | None:
    """One line for the phone notification: 'Futures: S&P +0.32% · Nasdaq +0.48%'."""
    rows = {r["symbol"]: r for r in (data or {}).get("markets") or []}
    bits = [f"{n} {rows[s]['change_pct']:+.2f}%" for s, n in (("ES=F", "S&P"), ("NQ=F", "Nasdaq")) if s in rows]
    return ("Futures: " + " · ".join(bits)) if bits else None
