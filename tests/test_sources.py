from datetime import datetime, timedelta, timezone

from backend.calendar_service import _earnings_dates, parse_econ_feed
from backend.news_sources import dedupe_recent, parse_rss, parse_yahoo_item

RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Stocks rally after CPI cools - Reuters</title><link>https://n.com/1</link>
<pubDate>Tue, 15 Dec 2026 13:40:00 GMT</pubDate><source url="https://reuters.com">Reuters</source></item>
<item><title>Fed holds rates steady</title><link>https://n.com/2</link></item>
</channel></rss>"""


def test_parse_rss():
    items = parse_rss(RSS)
    assert items[0]["title"] == "Stocks rally after CPI cools"
    assert items[0]["source"] == "Reuters"
    assert items[0]["published"].year == 2026
    assert items[1]["published"] is None


def test_parse_yahoo_both_shapes():
    new = parse_yahoo_item({"content": {"title": "Nvidia beats", "pubDate": "2026-12-15T12:00:00Z",
                                        "provider": {"displayName": "Barron's"},
                                        "canonicalUrl": {"url": "https://y.com/n"}, "summary": "<b>Big</b> quarter"}})
    assert new["source"] == "Barron's" and new["summary"] == "Big quarter" and new["published"].day == 15
    old = parse_yahoo_item({"title": "Apple slips", "publisher": "AP", "link": "https://y.com/a",
                            "providerPublishTime": 1_800_000_000})
    assert old["source"] == "AP" and old["published"] is not None
    assert parse_yahoo_item({"content": {}}) is None


def test_dedupe_recent_drops_old_and_duplicates():
    now = datetime.now(timezone.utc)
    items = [
        {"title": "Fed holds", "published": now, "source": "a", "url": ""},
        {"title": "Fed holds!", "published": now - timedelta(hours=1), "source": "b", "url": ""},
        {"title": "Ancient news", "published": now - timedelta(days=10), "source": "c", "url": ""},
        {"title": "Undated", "published": None, "source": "d", "url": ""},
    ]
    titles = [i["title"] for i in dedupe_recent(items)]
    assert titles == ["Fed holds", "Undated"]


def test_parse_econ_feed():
    rows = [
        {"title": "CPI m/m", "country": "USD", "date": "2026-12-15T08:30:00-05:00", "impact": "High",
         "forecast": "0.3%", "previous": "0.2%"},
        {"title": "Bank Holiday", "country": "USD", "date": "2026-12-25T00:00:00-05:00", "impact": "Holiday"},
        {"title": "German ZEW", "country": "EUR", "date": "2026-12-15T05:00:00-05:00", "impact": "High"},
        {"title": "FOMC Member Speaks", "country": "USD", "date": "2026-12-16T13:00:00-05:00", "impact": "Medium"},
    ]
    ev = parse_econ_feed(rows)
    assert [e["title"] for e in ev] == ["CPI m/m", "FOMC Member Speaks"]
    assert ev[0]["time_et"] == "8:30 AM ET" and ev[0]["category"] == "inflation" and ev[0]["importance"] == "high"
    assert "0.3%" in ev[0]["notes"]
    assert ev[1]["category"] == "fed" and ev[1]["time_et"] == "1:00 PM ET"


def test_earnings_dates_dict_shape():
    from datetime import date
    assert _earnings_dates({"Earnings Date": [date(2027, 1, 28)]}) == [date(2027, 1, 28)]
    assert _earnings_dates({}) == [] and _earnings_dates(None) == []
