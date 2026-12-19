"""Shared test setup."""

import pytest


@pytest.fixture(autouse=True)
def no_breadth_download(monkeypatch):
    """Tests never download the biggest stocks / RSP / 2-year yield: as if Yahoo sent nothing."""
    from backend import breadth

    def offline(symbols):
        raise OSError("no network in tests")
    monkeypatch.setattr(breadth, "_changes", offline)
    breadth._cache.clear()


@pytest.fixture(autouse=True)
def no_option_chain_download(monkeypatch):
    """Tests never download the SPY option chain for the positioning estimate."""
    from backend import positioning

    def offline(now):
        raise OSError("no network in tests")
    monkeypatch.setattr(positioning, "_download", offline)
    positioning._cache.clear()
