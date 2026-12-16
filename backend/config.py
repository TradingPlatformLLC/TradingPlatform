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


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    ollama_host: str = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
    ollama_model: str = os.environ.get("OLLAMA_MODEL", "qwen3.5:4b")
    # Thinking mode for models that support it (e.g. Qwen): off is much faster and works well for
    # this kind of scoring; "on" may score a little more carefully; "auto" uses the model's default.
    ollama_think: str = os.environ.get("OLLAMA_THINK", "off").strip().lower()
    ollama_num_ctx: int = int(_float("OLLAMA_NUM_CTX", 8192))
    ollama_concurrency: int = max(1, int(_float("OLLAMA_CONCURRENCY", 1)))
    demo_mode: bool = os.environ.get("DEMO_MODE", "0").strip().lower() in {"1", "true", "yes"}
    weight_news: float = _float("WEIGHT_NEWS", 0.55)
    weight_technicals: float = _float("WEIGHT_TECHNICALS", 0.45)
    auto_scan_time: str = os.environ.get("AUTO_SCAN_TIME", "").strip()
    ticker: str = "SPY"  # this platform only trades SPY options


settings = Settings()
DATA_DIR.mkdir(parents=True, exist_ok=True)
