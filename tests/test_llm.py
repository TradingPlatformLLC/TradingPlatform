"""The local-model client must never leave a scan hanging."""

import asyncio
import dataclasses
from types import SimpleNamespace

from pydantic import BaseModel

from backend import llm


class Answer(BaseModel):
    score: int


class FakeClient:
    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.calls = []

    async def chat(self, **kw):
        self.calls.append(kw)
        return await self.behaviour(kw)


def run(monkeypatch, behaviour, **overrides):
    client = FakeClient(behaviour)
    monkeypatch.setattr(llm, "_client", lambda: client)
    monkeypatch.setattr(llm, "_think_supported", True)
    monkeypatch.setattr(llm, "settings", dataclasses.replace(llm.settings, ollama_think="on", **overrides))
    return asyncio.run(llm.structured("sys", "prompt", Answer)), client


def reply(content, done_reason="stop"):
    return SimpleNamespace(message=SimpleNamespace(content=content), done_reason=done_reason)


def test_slow_thinking_call_times_out_and_retries_without_thinking(monkeypatch):
    async def behaviour(kw):
        if kw.get("think"):
            await asyncio.sleep(5)  # a model stuck thinking
        return reply('{"score": 7}')

    out, client = run(monkeypatch, behaviour, ollama_timeout=0.05)
    assert out.score == 7
    assert [c.get("think") for c in client.calls] == [True, False]


def test_answer_cut_off_by_token_cap_retries_without_thinking(monkeypatch):
    async def behaviour(kw):
        if kw.get("think"):
            return reply("", done_reason="length")
        return reply('{"score": -3}')

    out, client = run(monkeypatch, behaviour)
    assert out.score == -3
    assert [c.get("think") for c in client.calls] == [True, False]
    assert client.calls[0]["options"]["num_predict"] == llm.settings.ollama_max_tokens
