"""Thin helpers around the Anthropic SDK: web research calls and structured-output calls."""

from __future__ import annotations

import logging
from typing import TypeVar

import anthropic
from pydantic import BaseModel

from .config import settings

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

# Server-side fallback: if the primary model declines a request, the API re-runs it on a
# fallback model inside the same call instead of returning an empty refusal.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
WEB_SEARCH_TOOL = {"type": "web_search_20260318", "name": "web_search", "max_uses": 6}

_client: anthropic.AsyncAnthropic | None = None


def client() -> anthropic.AsyncAnthropic:
    """Credentials resolve from ANTHROPIC_API_KEY or an `ant auth login` profile."""
    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic()
    return _client


class ResearchResult(BaseModel):
    text: str
    sources: list[dict]  # {"title", "url"}


async def research(system: str, prompt: str, max_searches: int = 6, effort: str = "medium") -> ResearchResult:
    """Run one web-research request and return Claude's written findings plus the sources it saw."""
    tools = [{**WEB_SEARCH_TOOL, "max_uses": max_searches}]
    messages: list[dict] = [{"role": "user", "content": prompt}]
    kwargs: dict = {}
    response = None
    for _ in range(6):  # resume server-side tool loops that hit their iteration limit
        response = await client().beta.messages.create(
            model=settings.model,
            max_tokens=16000,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            system=system,
            thinking={"type": "adaptive"},
            output_config={"effort": effort},
            tools=tools,
            messages=messages,
            **kwargs,
        )
        if response.stop_reason != "pause_turn":
            break
        messages.append({"role": "assistant", "content": response.content})
        container = getattr(response, "container", None)
        if container is not None:
            kwargs["container"] = container.id

    if response is None or response.stop_reason == "refusal":
        return ResearchResult(text="(research unavailable: request declined)", sources=[])

    texts, sources, seen = [], [], set()
    for msg_content in [m["content"] for m in messages if m["role"] == "assistant"] + [response.content]:
        for block in msg_content:
            if block.type == "text":
                texts.append(block.text)
            elif block.type == "web_search_tool_result" and isinstance(block.content, list):
                for r in block.content:
                    url = getattr(r, "url", None)
                    if url and url not in seen:
                        seen.add(url)
                        sources.append({"title": getattr(r, "title", url), "url": url})
    return ResearchResult(text="\n".join(texts).strip(), sources=sources)


async def structured(system: str, prompt: str, model_cls: type[T], effort: str = "high") -> T:
    """Ask Claude for a response that is validated against a Pydantic model."""
    response = await client().beta.messages.parse(
        model=settings.model,
        max_tokens=16000,
        betas=[FALLBACK_BETA],
        fallbacks="default",
        system=system,
        thinking={"type": "adaptive"},
        output_config={"effort": effort},
        messages=[{"role": "user", "content": prompt}],
        output_format=model_cls,
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("Claude declined to produce the structured response")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("structured response was cut off (max_tokens)")
    if response.parsed_output is None:
        raise RuntimeError("structured response could not be parsed")
    return response.parsed_output
