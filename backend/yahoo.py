"""One Yahoo Finance (yfinance) request at a time.

yfinance shares one web session (cookies, a login "crumb") between all its calls and isn't safe to
use from several threads at once; Yahoo also rate-limits bursts of requests. The full scan downloads
SPY's charts, the calendar's earnings dates and the categories' Yahoo headlines at the same time, so
every yfinance call goes through this lock. Google News and other sources aren't affected.
"""

from __future__ import annotations

import threading

LOCK = threading.RLock()
