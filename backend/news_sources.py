"""Collect recent headlines for each category from free, key-less sources.

A local Ollama model cannot browse the web, so the app gathers the news itself:
  - Google News RSS search feeds (one per query in backend/categories.py)
  - Yahoo Finance news for the category's tickers (via yfinance)
Headlines are de-duplicated, limited to the last few days, and newest first.
"""

from __future__ import annotations

import logging
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from .categories import Category

log = logging.getLogger(__name__)
USER_AGENT = "Mozilla/5.0 (compatible; spy-options-desk/1.0)"
GOOGLE_NEWS = "https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()


def parse_rss(xml_text: str) -> list[dict]:
    items = []
    root = ET.fromstring(xml_text)
    for it in root.iter("item"):
        title = _clean(it.findtext("title", ""))
        source = _clean(it.findtext("source", ""))
        if source and title.endswith(f" - {source}"):
            title = title[: -len(source) - 3]
        published = None
        if it.findtext("pubDate"):
            try:
                published = parsedate_to_datetime(it.findtext("pubDate")).astimezone(timezone.utc)
            except (TypeError, ValueError):
                pass
        items.append({"title": title, "source": source, "url": it.findtext("link", ""),
                      "published": published, "summary": ""})
    return items


def google_news(query: str, days: int = 2, timeout: float = 10) -> list[dict]:
    url = GOOGLE_NEWS.format(q=urllib.parse.quote(f"{query} when:{days}d"))
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return parse_rss(resp.read().decode("utf-8", errors="replace"))


def parse_yahoo_item(raw: dict) -> dict | None:
    """yfinance has returned two news shapes over time; accept both."""
    c = raw.get("content") if isinstance(raw.get("content"), dict) else None
    if c:  # newer shape
        url = (c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url") or ""
        published = None
        if c.get("pubDate"):
            try:
                published = datetime.fromisoformat(c["pubDate"].replace("Z", "+00:00"))
            except ValueError:
                pass
        title, source, summary = c.get("title", ""), (c.get("provider") or {}).get("displayName", ""), c.get("summary", "")
    else:  # older shape
        url = raw.get("link", "")
        ts = raw.get("providerPublishTime")
        published = datetime.fromtimestamp(ts, tz=timezone.utc) if ts else None
        title, source, summary = raw.get("title", ""), raw.get("publisher", ""), ""
    if not title:
        return None
    return {"title": _clean(title), "source": source or "Yahoo Finance", "url": url,
            "published": published, "summary": _clean(summary)[:300]}


def yahoo_news(symbol: str) -> list[dict]:
    import yfinance as yf

    from .yahoo import LOCK

    with LOCK:  # one yfinance call at a time (see yahoo.py)
        raw = yf.Ticker(symbol).news or []
    return [i for i in (parse_yahoo_item(r) for r in raw) if i]


def dedupe_recent(items: list[dict], max_age_hours: int = 72, limit: int = 25) -> list[dict]:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=max_age_hours)
    seen, out = set(), []
    for it in sorted(items, key=lambda i: i["published"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True):
        if it["published"] and it["published"] < cutoff:
            continue
        key = re.sub(r"[^a-z0-9]", "", it["title"].lower())[:60]
        if key and key not in seen:
            seen.add(key)
            out.append(it)
    return out[:limit]


# How the news sources did since the last full scan's health check (health.check_news).
stats: dict = {}


def _count(kind: str, items: int = 0, error: str | None = None) -> None:
    s = stats.setdefault(kind, {"calls": 0, "failures": 0, "items": 0, "last_error": None})
    s["calls"] += 1
    s["items"] += items
    if error:
        s["failures"] += 1
        s["last_error"] = error


def take_stats() -> dict:
    """The counts so far, and start counting again."""
    out = {k: dict(v) for k, v in stats.items()}
    stats.clear()
    return out


def collect(cat: Category) -> tuple[list[dict], list[str]]:
    """Return (headlines, errors) for a category. Sources that fail are skipped, not fatal."""
    jobs = [("google", q) for q in cat.queries] + [("yahoo", t) for t in cat.tickers]
    items, errors = [], []

    def run(job):
        kind, arg = job
        return google_news(arg) if kind == "google" else yahoo_news(arg)

    with ThreadPoolExecutor(max_workers=6) as pool:
        for job, fut in [(j, pool.submit(run, j)) for j in jobs]:
            try:
                got = fut.result()
                items.extend(got)
                _count(job[0], len(got))
            except Exception as exc:
                _count(job[0], error=f"{type(exc).__name__}: {exc}"[:160])
                errors.append(f"{job[0]}:{job[1]}: {type(exc).__name__}")
                log.warning("news source failed %s: %s", job, exc)
    return dedupe_recent(items), errors


def as_prompt_lines(items: list[dict]) -> str:
    lines = []
    for i, it in enumerate(items, 1):
        when = it["published"].strftime("%b %d %H:%M UTC") if it["published"] else "date unknown"
        line = f"{i}. [{when}] {it['title']} ({it['source']})"
        if it.get("summary"):
            line += f" – {it['summary']}"
        lines.append(line)
    return "\n".join(lines)
