from backend.calendar_service import get_events
from backend.event_info import enrich


def _e(title, category="economy", importance="high", source="computed"):
    return enrich({"date": "2026-12-18", "title": title, "category": category,
                   "importance": importance, "source": source, "time_et": "", "notes": ""})


def test_cpi_links_and_category():
    e = _e("CPI m/m", "inflation", source="econ-feed")
    urls = [l["url"] for l in e["links"]]
    assert e["news_category"] == "inflation"
    assert any("bls.gov/cpi" in u for u in urls)
    assert any("forexfactory.com" in u for u in urls)
    assert urls[-1].startswith("https://news.google.com/search?q=CPI%20m%2Fm%20December%202026")


def test_fed_and_earnings():
    assert _e("FOMC Member Speaks", "fed")["news_category"] == "fed_rates"
    nv = _e("NVDA earnings", "earnings")
    assert nv["match_terms"] == ["NVDA", "Nvidia"]
    assert "move SPY itself" in nv["about"]
    assert any("finance.yahoo.com/quote/NVDA" in l["url"] for l in nv["links"])


def test_word_boundaries_and_fallback():
    e = _e("Consumer Optimism Index")  # must not match "ism"
    assert e["news_category"] == "" and len(e["links"]) == 1
    assert "news" in e["links"][0]["title"].lower()


def test_calendar_events_are_enriched():
    ev = get_events(60)
    assert ev and all("about" in e and e["links"] for e in ev)
