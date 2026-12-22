"""Local LLM calls through Ollama, with JSON output validated against a Pydantic model."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from types import SimpleNamespace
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


def model_name() -> str:
    """The model scans and chat use: the one picked in Settings → AI, else OLLAMA_MODEL."""
    from . import user_settings

    return user_settings.get().get("ai_model") or settings.ollama_model


async def check_ready() -> None:
    """Fail fast with a helpful message if Ollama isn't running or the model isn't pulled."""
    try:
        listing = await _client().list()
    except Exception as exc:
        raise LLMUnavailable(
            f"Can't reach Ollama at {settings.ollama_host}. Start the Ollama app (or run `ollama serve`)."
        ) from exc
    names = {m.model for m in listing.models}
    wanted = model_name()
    if wanted not in names and f"{wanted}:latest" not in names:
        raise LLMUnavailable(f"Ollama model '{wanted}' isn't installed. Run: ollama pull {wanted}")


_think_supported = True  # flipped off if the model rejects the think setting
_no_think_model: str | None = None  # the model that rejected it (another one picked in Settings may take it)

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


MIN_CTX = 16384  # one context size for every call (scan, chat): no model reloads, and room to think


def context_size() -> int:
    """The context window used for every call. Ollama reloads the model whenever this changes, so the
    scan, the final grade and Ask AI all use the same one."""
    return max(settings.ollama_num_ctx, MIN_CTX)


def answer_room(messages: list[dict]) -> int:
    """Tokens left for thinking and the answer once the prompt is in (about 3.5 characters a token)."""
    prompt = sum(len(m.get("content", "")) for m in messages) / 3.5
    return max(1024, int(context_size() - prompt - 512))


async def warm_up() -> None:
    """Load the model into memory (GPU) now, so the first real call doesn't wait for it.
    Runs while the news is still downloading; a failure here is harmless."""
    try:
        await asyncio.wait_for(_client().generate(model=model_name(), prompt="", keep_alive="15m",
                                                  options={"num_ctx": context_size()}),
                               timeout=settings.ollama_timeout)
    except Exception as exc:  # the real calls will report any problem
        log.info("model warm-up skipped: %s", exc)


def _think_value():
    """Thinking on/off from the gear menu (default: OLLAMA_THINK). OLLAMA_THINK=auto leaves it to the model."""
    rejected = not _think_supported and _no_think_model in (None, model_name())
    if rejected or settings.ollama_think not in {"on", "off", "true", "false"}:
        return None
    from . import user_settings

    return bool(user_settings.get()["ai_thinking"])


async def _collect(stream, budget: int | None) -> SimpleNamespace:
    """Read a streamed reply into one response. With `budget` (tokens), stop a model that is still
    thinking past it without having started the answer (done_reason "overthought")."""
    if not hasattr(stream, "__aiter__"):  # a plain (non-streamed) response
        return stream
    content, thinking, last, reason = [], [], None, None
    it = stream.__aiter__()
    async for part in it:
        last = part
        msg = part.message
        if getattr(msg, "thinking", None):
            thinking.append(msg.thinking)
        if msg.content:
            content.append(msg.content)
        if budget and not content and sum(map(len, thinking)) / 3.5 > budget:
            reason = "overthought"
            close = getattr(it, "aclose", None)
            if close:
                try:
                    await close()
                except Exception:
                    pass
            break
    resp = SimpleNamespace(message=SimpleNamespace(content="".join(content), thinking="".join(thinking)),
                           done_reason=reason or getattr(last, "done_reason", None),
                           eval_count=getattr(last, "eval_count", None), eval_duration=getattr(last, "eval_duration", None),
                           load_duration=getattr(last, "load_duration", None))
    return resp


async def _chat(messages: list[dict], schema: dict, allow_think: bool = True):
    global _think_supported, _no_think_model
    from ollama import ResponseError

    kwargs = dict(model=model_name(), messages=messages, format=schema, stream=True,
                  options={"temperature": 0.2, "num_ctx": context_size(), "num_predict": answer_room(messages)},
                  keep_alive="15m")
    think = _think_value() if allow_think else (False if _think_value() is not None else None)
    budget = settings.ollama_think_budget if think is not False else None

    async def call(**extra):
        t0 = time.monotonic()

        async def run():
            return await _collect(await _client().chat(**kwargs, **extra), budget)
        resp = await asyncio.wait_for(run(), timeout=settings.ollama_timeout)
        _record(resp, time.monotonic() - t0)
        return resp

    try:
        return await call(**({} if think is None else {"think": think}))
    except ResponseError as exc:
        if think is None or "think" not in str(exc).lower():
            raise
        # This model doesn't support the thinking switch: remember that and call it plainly.
        log.info("model %s does not accept the think setting; continuing without it", model_name())
        _think_supported = False
        _no_think_model = kwargs["model"]
        return await call()


def _with_notes(messages: list[dict], thinking: str) -> list[dict]:
    """The same request, with the model's reasoning so far handed back so it can answer right away."""
    notes = thinking.strip()[-8000:]
    if not notes:
        return messages
    return messages[:-1] + [{**messages[-1], "content": messages[-1]["content"]
                             + "\n\nYour reasoning so far (it is complete enough – use it and reply now with the "
                               "JSON only):\n" + notes}]


async def structured(system: str, prompt: str, model_cls: type[T], retries: int = 2) -> T:
    """Ask the local model for JSON matching `model_cls`, retrying if the output doesn't validate.

    Every call gets all the room the context has left after the prompt. A thinking model still
    reasoning past OLLAMA_THINK_BUDGET is stopped and asked to answer at once with thinking off,
    handed its reasoning so far, so nothing it worked out is wasted. A call that runs out of time
    is retried with thinking off, so the scan always finishes.
    """
    base = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    messages = base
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
        reason = getattr(resp, "done_reason", None)
        if reason == "overthought":  # expected now and then: finish from its notes, nothing lost
            log.info("model thought past %d tokens; answering from its reasoning with thinking off",
                     settings.ollama_think_budget)
            allow_think = False
            messages = _with_notes(base, getattr(resp.message, "thinking", "") or "")
            continue
        try:
            return model_cls.model_validate(json.loads(content))
        except (json.JSONDecodeError, ValidationError) as exc:
            last_err = exc
            if reason == "length":
                log.warning("model ran out of room before answering; retrying with thinking off")
                allow_think = False
                messages = _with_notes(base, getattr(resp.message, "thinking", "") or "")
                continue  # a cut-off answer isn't worth showing back to the model
            log.warning("model output failed validation, retrying: %s", exc)
            messages = messages + [{"role": "assistant", "content": content},
                                   {"role": "user", "content": f"That JSON was invalid ({exc}). Reply again with valid JSON only."}]
    raise RuntimeError(f"local model did not return valid JSON: {last_err}")
