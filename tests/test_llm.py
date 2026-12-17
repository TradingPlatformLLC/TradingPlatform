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
    assert client.calls[0]["options"]["num_predict"] == llm.answer_room(client.calls[0]["messages"])
    assert client.calls[0]["options"]["num_ctx"] >= 16384


class Stream:
    def __init__(self, parts):
        self.parts = list(parts)
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.parts:
            raise StopAsyncIteration
        return self.parts.pop(0)

    async def aclose(self):
        self.closed = True


def chunk(content="", thinking="", done_reason=None):
    return SimpleNamespace(message=SimpleNamespace(content=content, thinking=thinking), done_reason=done_reason,
                           eval_count=10, eval_duration=1e9, load_duration=0)


def test_long_thinking_is_stopped_and_answered_from_its_notes(monkeypatch):
    streams = []

    async def behaviour(kw):
        if kw.get("think"):
            st = Stream([chunk(thinking="Geopolitics looks calm; earnings strong. ")] * 2000)  # would go on and on
            streams.append(st)
            return st
        return Stream([chunk('{"score": 12}', done_reason="stop")])

    out, client = run(monkeypatch, behaviour, ollama_think_budget=1000)
    assert out.score == 12
    assert [c.get("think") for c in client.calls] == [True, False]
    assert streams[0].closed and len(streams[0].parts) > 1500       # stopped early, not waited out
    retry = client.calls[1]["messages"][-1]["content"]
    assert retry.startswith("prompt") and "Your reasoning so far" in retry and "earnings strong" in retry


def test_streamed_answer_is_joined(monkeypatch):
    async def behaviour(kw):
        return Stream([chunk(thinking="hmm"), chunk('{"sco'), chunk('re": 5}', done_reason="stop")])

    out, client = run(monkeypatch, behaviour)
    assert out.score == 5 and len(client.calls) == 1 and client.calls[0]["stream"] is True


def test_one_context_size_everywhere_even_with_an_old_setting(monkeypatch):
    monkeypatch.setattr(llm, "settings", dataclasses.replace(llm.settings, ollama_num_ctx=8192))
    assert llm.context_size() == 16384
    monkeypatch.setattr(llm, "settings", dataclasses.replace(llm.settings, ollama_num_ctx=32768))
    assert llm.context_size() == 32768
