"""Lightweight news check between full scans: no AI, just "what headlines are new since the scan?".

The full scan (news_agent.run_scan) has the local model read and score every category, which takes
minutes. This check only re-reads the same news feeds and lists headlines published after the last
full scan, so the dashboard can show that news has moved on and a new full scan may be worth it.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from . import news_sources
from .categories import CATEGORIES

MAX_ITEMS = 6


def _key(title: str) -> str:
    return " ".join((title or "").lower().split())


def check(brief: dict | None, now: datetime | None = None, collect=news_sources.collect) -> dict:
    """Return headlines per category published since `brief` was generated (last 24h if no brief)."""
    now = now or datetime.now(timezone.utc)
    since = datetime.fromisoformat(brief["generated_at"]) if brief else now - timedelta(hours=24)
    known: dict[str, set[str]] = {}
    for c in (brief or {}).get("categories", []):
        known[c["key"]] = {_key(s["title"]) for s in c.get("sources", [])} | {_key(e) for e in c.get("key_events", [])}

    out, total, failed = {}, 0, 0
    with ThreadPoolExecutor(max_workers=4) as pool:  # categories in parallel: seconds, not a minute
        results = list(pool.map(collect, CATEGORIES))
    for cat, (items, errors) in zip(CATEGORIES, results):
        failed += len(errors)
        seen = known.get(cat.key, set())
        new = [i for i in items if i["published"] and i["published"] > since and _key(i["title"]) not in seen]
        total += len(new)
        out[cat.key] = {
            "name": cat.name,
            "count": len(new),
            "items": [{"title": i["title"], "source": i["source"], "url": i["url"],
                       "published": i["published"].isoformat()} for i in new[:MAX_ITEMS]],
        }
    return {
        "checked_at": now.isoformat(),
        "since": brief["generated_at"] if brief else None,
        "total_new": total,
        "failed_sources": failed,
        "categories": out,
    }
