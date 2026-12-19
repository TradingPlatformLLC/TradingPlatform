"""The local AI models: which are installed in Ollama, which one the app uses, and downloading a
bigger one from Settings → AI (Ollama's /api/pull, with progress)."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from .config import settings
from .llm import model_name

log = logging.getLogger(__name__)

# Models worth suggesting for a 12 GB graphics card (sizes are the download / memory needed).
SUGGESTED = {
    "qwen3.5:9b": "The default. About 6.6 GB, fast.",
    "qwen3:14b": "Bigger and more careful. About 9.3 GB: fits a 12 GB card; full scans take roughly 1.5–2× longer.",
}

pull_state: dict = {"model": None, "status": "", "completed": 0, "total": 0, "error": None, "done": True}
_pull_task: asyncio.Task | None = None


def _client():
    from ollama import AsyncClient

    return AsyncClient(host=settings.ollama_host)


async def installed() -> list[dict]:
    """Installed models (name, size in GB). Empty if Ollama can't be reached."""
    if settings.demo_mode:
        return [{"name": "qwen3.5:9b", "size_gb": 6.6}]
    try:
        listing = await asyncio.wait_for(_client().list(), 5)
    except Exception as exc:  # Ollama not running
        log.info("can't list Ollama models: %s", exc)
        return []
    return sorted(({"name": m.model, "size_gb": round((m.size or 0) / 1e9, 1)} for m in listing.models),
                  key=lambda m: m["name"])


def _same(a: str, b: str) -> bool:
    return a == b or a == f"{b}:latest" or b == f"{a}:latest"


async def overview() -> dict:
    have = await installed()
    names = [m["name"] for m in have]
    return {"current": model_name(), "default": settings.ollama_model, "installed": have,
            "suggested": [{"name": n, "note": note, "installed": any(_same(n, x) for x in names)}
                          for n, note in SUGGESTED.items()],
            "ollama_ok": bool(have), "pull": dict(pull_state)}


async def _pull(name: str) -> None:
    pull_state.update(model=name, status="starting", completed=0, total=0, error=None, done=False,
                      started_at=datetime.now().isoformat())
    try:
        if settings.demo_mode:
            for i in range(1, 11):
                pull_state.update(status="downloading", completed=i * 10, total=100)
                await asyncio.sleep(0.3)
        else:
            async for part in await _client().pull(name, stream=True):
                pull_state["status"] = part.status or pull_state["status"]
                if part.total:
                    pull_state.update(completed=part.completed or 0, total=part.total)
        pull_state.update(status="success", done=True)
    except Exception as exc:
        log.warning("model download failed: %s", exc)
        pull_state.update(error=str(exc) or type(exc).__name__, done=True)


def start_pull(name: str) -> dict:
    """Start downloading `name` in the background (one download at a time)."""
    global _pull_task
    if not pull_state["done"]:
        raise ValueError(f"already downloading {pull_state['model']}")
    if name not in SUGGESTED:
        raise ValueError("pick one of the suggested models")
    _pull_task = asyncio.get_running_loop().create_task(_pull(name))
    return dict(pull_state, model=name, done=False, status="starting")
