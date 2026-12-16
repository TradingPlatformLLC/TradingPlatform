from datetime import date

from backend.market_calendar import computed_events, is_trading_day, monthly_opex, nyse_holidays


def test_2026_holidays():
    h = nyse_holidays(2026)
    assert date(2026, 4, 3) in h        # Good Friday
    assert date(2026, 7, 3) in h        # July 4 is a Saturday -> observed Friday
    assert date(2026, 11, 26) in h      # Thanksgiving
    assert date(2026, 12, 25) in h


def test_new_year_on_saturday_not_observed_friday():
    assert date(2021, 12, 31) not in nyse_holidays(2022)
    assert is_trading_day(date(2021, 12, 31))


def test_opex():
    assert monthly_opex(2026, 12) == date(2026, 12, 18)
    assert monthly_opex(2027, 3) == date(2027, 3, 19)


def test_computed_events_window():
    ev = computed_events(date(2026, 12, 1), date(2026, 12, 31))
    titles = [e["title"] for e in ev]
    assert any("Quad witching" in t for t in titles)
    assert any("FOMC" in t for t in titles)
    assert any("Christmas" in t for t in titles)
