"""Tiny JSON file store under data/ (one file per key)."""

from __future__ import annotations

import json
import os
import tempfile

from .config import DATA_DIR


def _path(key: str):
    return DATA_DIR / f"{key}.json"


def save(key: str, value) -> None:
    fd, tmp = tempfile.mkstemp(dir=DATA_DIR, suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(value, f, indent=2, default=str)
    os.replace(tmp, _path(key))


def load(key: str, default=None):
    p = _path(key)
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text())
    except json.JSONDecodeError:
        return default
