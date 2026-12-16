"""Local LLM calls through Ollama, with JSON output validated against a Pydantic model."""

from __future__ import annotations

import json
import logging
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


async def structured(system: str, prompt: str, model_cls: type[T], retries: int = 2) -> T:
    """Ask the local model for JSON matching `model_cls`, retrying if the output doesn't validate."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    last_err: Exception | None = None
    for _ in range(retries + 1):
        resp = await _client().chat(
            model=settings.ollama_model,
            messages=messages,
            format=model_cls.model_json_schema(),
            options={"temperature": 0.2, "num_ctx": settings.ollama_num_ctx},
            keep_alive="15m",
        )
        content = resp.message.content or ""
        try:
            return model_cls.model_validate(json.loads(content))
        except (json.JSONDecodeError, ValidationError) as exc:
            last_err = exc
            log.warning("model output failed validation, retrying: %s", exc)
            messages += [{"role": "assistant", "content": content},
                         {"role": "user", "content": f"That JSON was invalid ({exc}). Reply again with valid JSON only."}]
    raise RuntimeError(f"local model did not return valid JSON: {last_err}")
