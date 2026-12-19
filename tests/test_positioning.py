"""Options positioning estimated from the SPY option chain."""

from datetime import datetime

import pandas as pd
import pytest

from backend import positioning
from backend.positioning import ET

NOW = datetime(2026, 12, 15, 9, 0, tzinfo=ET)  # a Tuesday, before the open


def side(strikes, oi, iv=0.15, volume=None):
    return pd.DataFrame({"strike": strikes, "openInterest": oi, "impliedVolatility": iv,
                         "volume": volume if volume is not None else [0] * len(strikes)})


def test_gamma_is_biggest_at_the_money():
    atm = positioning.bs_gamma(600, 600, 0.15, 1 / 252)
    assert atm > positioning.bs_gamma(600, 610, 0.15, 1 / 252) > 0
    assert positioning.bs_gamma(600, 600, 0, 1 / 252) == 0


def test_calls_give_dealers_long_gamma_and_puts_short():
    calls_only = positioning.analyze([("2026-12-15", side([600], [10000]), side([600], [0]))], 600, NOW)
    puts_only = positioning.analyze([("2026-12-15", side([600], [0]), side([600], [10000]))], 600, NOW)
    assert calls_only["regime"] == "long" and calls_only["net_gex"] > 0
    assert puts_only["regime"] == "short" and puts_only["net_gex"] == -calls_only["net_gex"]


def test_walls_flip_max_pain_and_ratios():
    ks = [590, 595, 600, 605, 610]
    calls = side(ks, [100, 200, 1000, 5000, 800], volume=[10, 10, 100, 300, 50])
    puts = side(ks, [800, 6000, 1500, 200, 100], volume=[50, 400, 200, 10, 10])
    p = positioning.analyze([("2026-12-16", calls, puts)], 601, NOW)
    assert p["call_wall"] == 605 and p["put_wall"] == 595
    assert p["pcr_oi"] == pytest.approx(8600 / 7100, abs=0.01)
    assert p["pcr_volume"] == pytest.approx(670 / 470, abs=0.01)
    assert p["flip"] is not None and 590 < p["flip"] < 610
    assert p["above_flip"] == (601 >= p["flip"])
    assert p["max_pain"] == 600


def test_junk_implied_volatility_is_replaced():
    calls = side([600, 605], [1000, 1000], iv=[0.15, 0.00001])
    p = positioning.analyze([("2026-12-16", calls, side([600, 605], [0, 0]))], 600, NOW)
    assert p["net_gex"] > 0 and all(s["net"] > 0 for s in p["strikes"])


def test_skew_puts_over_calls():
    ks = [590, 591, 600, 609, 610]
    calls = side(ks, [100] * 5, iv=[0.20, 0.20, 0.15, 0.12, 0.12])
    puts = side(ks, [100] * 5, iv=[0.22, 0.22, 0.15, 0.13, 0.13])
    p = positioning.analyze([("2026-12-16", calls, puts)], 600, NOW)
    assert p["skew"] == pytest.approx(22 - 12, abs=0.1)


def test_no_open_interest_means_no_estimate():
    assert positioning.analyze([("2026-12-16", side([600], [0]), side([600], [0]))], 600, NOW) is None


def test_lines_for_the_ai_and_the_phone():
    p = positioning.analyze(positioning._demo_chains(600, NOW), 600, NOW)
    assert positioning.summary_lines(p)[0].startswith("OPTIONS POSITIONING")
    line = positioning.short_line(p)
    assert line.startswith(f"Dealers {p['regime']} gamma") and "walls" in line
    assert positioning.summary_lines(None) == [] and positioning.short_line({}) is None


def test_a_failed_download_returns_the_last_reading_or_nothing(monkeypatch):
    assert positioning.fetch(600, force=True, now=NOW) == {}
    chains = [("2026-12-16", side([600, 605], [1000, 3000]), side([600, 595], [2000, 500]))]
    monkeypatch.setattr(positioning, "_download", lambda now: (chains, 600.0))
    first = positioning.fetch(None, force=True, now=NOW)
    assert first["source"] == "live" and first["spot"] == 600.0

    def offline(now):
        raise OSError("down")
    monkeypatch.setattr(positioning, "_download", offline)
    assert positioning.fetch(600, force=True, now=NOW) == first


def test_predictions_save_the_positioning(tmp_path, monkeypatch):
    from backend import learning, storage

    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)

    pos = positioning.analyze(positioning._demo_chains(600, NOW), 600, NOW)
    rec = learning.make_prediction({"categories": []}, {"score": 0.0, "price": 600, "indicators": {}, "positioning": pos},
                                   learning.load_model(), NOW)
    assert rec["positioning"]["regime"] == pos["regime"] and "strikes" not in rec["positioning"]
