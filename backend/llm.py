"""Local LLM calls through Ollama, with JSON output validated against a Pydantic model."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from .config import settings

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(RuntimeError):
    pass


def _client():
    from ollama import AsyncClient

    return AsyncClient(host=settings.ollama_host)


async def check_ready() -> None:
    """Fail fast with a helpful message if Ollama isn't running or the model isn't pulled."""
    try:
        listing = await _client().list()
    except Exception as exc:
        raise LLMUnavailable(
            f"Can't reach Ollama at {settings.ollama_host}. Start the Ollama app (or run `ollama serve`)."
        ) from exc
    names = {m.model for m in listing.models}
    wanted = settings.ollama_model
    if wanted not in names and f"{wanted}:latest" not in names:
        raise LLMUnavailable(f"Ollama model '{wanted}' isn't installed. Run: ollama pull {wanted}")


_think_supported = True  # flipped off if the model rejects the think setting

# Timing of the model calls since the last reset_stats(), so a scan can say where its time went.
stats = {"calls": 0, "seconds": 0.0, "tokens": 0, "gen_seconds": 0.0, "load_seconds": 0.0}


def reset_stats() -> None:
    stats.update(calls=0, seconds=0.0, tokens=0, gen_seconds=0.0, load_seconds=0.0)


def _record(resp, seconds: float) -> None:
    stats["calls"] += 1
    stats["seconds"] += seconds
    stats["tokens"] += getattr(resp, "eval_count", None) or 0
    stats["gen_seconds"] += (getattr(resp, "eval_duration", None) or 0) / 1e9
    stats["load_seconds"] += (getattr(resp, "load_duration", None) or 0) / 1e9


async def warm_up() -> None:
    """Load the model into memory (GPU) now, so the first real call doesn't wait for it.
    Runs while the news is still downloading; a failure here is harmless."""
    try:
        await asyncio.wait_for(_client().generate(model=settings.ollama_model, prompt="", keep_alive="15m"),
                               timeout=settings.ollama_timeout)
    except Exception as exc:  # the real calls will report any problem
        log.info("model warm-up skipped: %s", exc)


def _think_value():
    """Thinking on/off from the gear menu (default: OLLAMA_THINK). OLLAMA_THINK=auto leaves it to the model."""
    if not _think_supported or settings.ollama_think not in {"on", "off", "true", "false"}:
        return None
    from . import user_settings

    return bool(user_settings.get()["ai_thinking"])


async def _chat(messages: list[dict], schema: dict, allow_think: bool = True):
    global _think_supported
    from ollama import ResponseError

    kwargs = dict(model=settings.ollama_model, messages=messages, format=schema,
                  options={"temperature": 0.2, "num_ctx": settings.ollama_num_ctx,
                           "num_predict": settings.ollama_max_tokens},
                  keep_alive="15m")
    think = _think_value() if allow_think else (False if _think_value() is not None else None)

    async def call(**extra):
        t0 = time.monotonic()
        resp = await asyncio.wait_for(_client().chat(**kwargs, **extra), timeout=settings.ollama_timeout)
        _record(resp, time.monotonic() - t0)
        return resp

    try:
        return await call(**({} if think is None else {"think": think}))
    except ResponseError as exc:
        if think is None or "think" not in str(exc).lower():
            raise
        # This model doesn't support the thinking switch: remember that and call it plainly.
        log.info("model %s does not accept the think setting; continuing without it", settings.ollama_model)
        _think_supported = False
        return await call()


async def structured(system: str, prompt: str, model_cls: type[T], retries: int = 2) -> T:
    """Ask the local model for JSON matching `model_cls`, retrying if the output doesn't validate.

    If a call runs out of time or tokens (usually a thinking model that keeps reasoning), the
    remaining attempts run with thinking off so the scan always finishes.
    """
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    last_err: Exception | None = None
    allow_think = True
    for _ in range(retries + 1):
        try:
            resp = await _chat(messages, model_cls.model_json_schema(), allow_think)
        except asyncio.TimeoutError:
            last_err = TimeoutError(f"no answer within {settings.ollama_timeout:.0f}s")
            log.warning("model call timed out after %.0fs; retrying with thinking off", settings.ollama_timeout)
            allow_think = False
            continue
        content = resp.message.content or ""
        try:
            return model_cls.model_validate(json.loads(content))
        except (json.JSONDecodeError, ValidationError) as exc:
            last_err = exc
            if getattr(resp, "done_reason", None) == "length":
                log.warning("model ran out of tokens before answering; retrying with thinking off")
                allow_think = False
                continue  # a cut-off answer isn't worth showing back to the model
            log.warning("model output failed validation, retrying: %s", exc)
            messages += [{"role": "assistant", "content": content},
                         {"role": "user", "content": f"That JSON was invalid ({exc}). Reply again with valid JSON only."}]
    raise RuntimeError(f"local model did not return valid JSON: {last_err}")
