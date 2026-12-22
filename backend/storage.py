"""Tiny JSON file store under data/ (one file per key).

Writes go to a temporary file that then replaces the real one, so a crash never leaves half a file.
On Windows that replacement is refused for a moment while another thread (or an antivirus) has the file
open, so both reading and replacing are retried briefly. A file that can't be parsed is set aside, never
silently overwritten, and the irreplaceable ones (KEEP_BACKUPS) fall back to the last daily backup.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
import time
from datetime import date

from .config import DATA_DIR

log = logging.getLogger(__name__)

RETRIES, RETRY_WAIT = 20, 0.05  # up to about a second
KEEP_BACKUPS = {"predictions": 7, "model": 7, "user_settings": 3}  # key: daily backups kept


def _path(key: str):
    return DATA_DIR / f"{key}.json"


def _patiently(fn):
    for attempt in range(RETRIES):
        try:
            return fn()
        except PermissionError:  # Windows: the file is open elsewhere right now
            if attempt == RETRIES - 1:
                raise
            time.sleep(RETRY_WAIT)


def _backups(key: str) -> list:
    """The key's daily backups, newest first."""
    return sorted((DATA_DIR / "backups").glob(f"{key}_????-??-??.json"), reverse=True)


def _backup(key: str) -> None:
    """Before the day's first change to an irreplaceable file, keep a copy of it as it was."""
    src, folder = _path(key), DATA_DIR / "backups"
    dst = folder / f"{key}_{date.today().isoformat()}.json"
    if dst.exists() or not src.exists():
        return
    try:
        json.loads(src.read_text(encoding="utf-8"))  # never back up a damaged file
        folder.mkdir(exist_ok=True)
        shutil.copyfile(src, dst)
        for old in _backups(key)[KEEP_BACKUPS[key]:]:
            old.unlink()
    except (OSError, ValueError) as exc:  # a failed backup mustn't stop the save
        log.warning("couldn't back up %s: %s", key, exc)


def save(key: str, value) -> None:
    text = json.dumps(value, indent=2, default=str)
    if key in KEEP_BACKUPS:
        _backup(key)
    fd, tmp = tempfile.mkstemp(dir=DATA_DIR, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        _patiently(lambda: os.replace(tmp, _path(key)))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load(key: str, default=None):
    p = _path(key)
    if not p.exists():
        return default
    try:
        return json.loads(_patiently(lambda: p.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return default
    except ValueError:  # damaged (e.g. the PC lost power while the disk was writing)
        log.error("%s is damaged; setting it aside as %s.damaged", p.name, p.name)
        try:
            _patiently(lambda: os.replace(p, p.with_name(p.name + ".damaged")))
        except OSError:
            pass
    for b in _backups(key) if key in KEEP_BACKUPS else []:
        try:
            value = json.loads(b.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        log.warning("%s restored from the backup %s", key, b.name)
        save(key, value)
        return value
    return default
