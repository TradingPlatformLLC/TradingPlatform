"""Application settings, read from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:  # python-dotenv is optional
    pass

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
FRONTEND_DIR = ROOT_DIR / "frontend"


def _version() -> str:
    """The version in the VERSION file (start.bat compares it with the running app's, to restart an
    older copy still running after an update)."""
    try:
        return (ROOT_DIR / "VERSION").read_text(encoding="utf-8").strip() or "unknown"
    except OSError:
        return "unknown"


APP_VERSION = _version()


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    ollama_host: str = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
    ollama_model: str = os.environ.get("OLLAMA_MODEL", "qwen3.5:9b")
    # Thinking mode for models that support it (e.g. Qwen): "on" lets the model reason before it
    # scores (slower, more careful); "off" is faster; "auto" uses the model's own default.
    ollama_think: str = os.environ.get("OLLAMA_THINK", "on").strip().lower()
    ollama_num_ctx: int = int(_float("OLLAMA_NUM_CTX", 16384))
    ollama_concurrency: int = max(1, int(_float("OLLAMA_CONCURRENCY", 1)))
    # Each call may write whatever room the context has left after its prompt (llm.answer_room), and
    # may take at most ollama_timeout seconds.
    # Thinking a scan's AI call may do before it must answer (tokens). Past it, the call is stopped and
    # asked to answer straight away from its notes so far, so no thinking is wasted.
    ollama_think_budget: int = max(500, int(_float("OLLAMA_THINK_BUDGET", 3000)))
    ollama_timeout: float = max(30.0, _float("OLLAMA_TIMEOUT", 300))
    demo_mode: bool = os.environ.get("DEMO_MODE", "0").strip().lower() in {"1", "true", "yes"}
    weight_news: float = _float("WEIGHT_NEWS", 0.55)
    weight_technicals: float = _float("WEIGHT_TECHNICALS", 0.45)
    auto_scan_time: str = os.environ.get("AUTO_SCAN_TIME", "").strip()
    # Run a full AI scan when the program starts (skipped if one ran in the last hour).
    scan_on_start: bool = os.environ.get("SCAN_ON_START", "1").strip().lower() in {"1", "true", "yes", "on"}
    # Between full scans, a quick update (no AI) refreshes SPY, the calendar, grading and a headline
    # check every this many minutes. 0 turns the automatic quick update off.
    quick_update_minutes: float = max(0.0, _float("QUICK_UPDATE_MINUTES", 15))
    # Phone notifications (notify.py): the ntfy server. The free public one works; set your own if you run one.
    ntfy_server: str = os.environ.get("NTFY_SERVER", "https://ntfy.sh").strip() or "https://ntfy.sh"
    ticker: str = "SPY"  # this platform only trades SPY options


settings = Settings()
DATA_DIR.mkdir(parents=True, exist_ok=True)
