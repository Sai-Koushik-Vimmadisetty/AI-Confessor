"""The provider clients against a local server that speaks their wire formats."""

import asyncio
import json
import logging
import socket

import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.config import Settings
from app.llm import AnthropicLLM, LLMError, MockLLM, OpenAILLM, ReliableLLM, build_llm

ASK = [{"role": "user", "content": "hello"}]


def sse(events):
    async def body():
        for event in events:
            name = f"event: {event['type']}\n" if "type" in event else ""
            yield f"{name}data: {json.dumps(event)}\n\n"

    return StreamingResponse(body(), media_type="text/event-stream")


class Stub:
    def __init__(self):
        self.requests, self.status, self.stop_reason = [], 200, "end_turn"
        self.app = FastAPI()
        self.app.post("/v1/messages")(self.messages)
        self.app.post("/v1/chat/completions")(self.completions)

    async def messages(self, request: Request):
        self.requests.append(await request.json())
        if self.status != 200:
            error = {"type": "authentication_error", "message": "bad key sk-ant-SECRET"}
            return JSONResponse({"type": "error", "error": error}, self.status)
        usage = {"input_tokens": 5, "output_tokens": 1}
        message = {
            "id": "msg_1", "type": "message", "role": "assistant", "content": [],
            "model": "m", "stop_reason": None, "stop_sequence": None, "usage": usage,
        }  # fmt: skip

        def text(i, t):
            return {
                "type": "content_block_delta",
                "index": i,
                "delta": {"type": "text_delta", "text": t},
            }

        thinking = {"type": "thinking", "thinking": "", "signature": ""}
        return sse(
            [
                {"type": "message_start", "message": message},
                {"type": "content_block_start", "index": 0, "content_block": thinking},
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "thinking_delta", "thinking": "PRIVATE"},
                },
                {"type": "content_block_stop", "index": 0},
                {
                    "type": "content_block_start",
                    "index": 1,
                    "content_block": {"type": "text", "text": ""},
                },
                text(1, "Hi "),
                text(1, "there."),
                {"type": "content_block_stop", "index": 1},
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": self.stop_reason, "stop_sequence": None},
                    "usage": usage,
                },
                {"type": "message_stop"},
            ]
        )

    async def completions(self, request: Request):
        self.requests.append(await request.json())
        if self.status != 200:
            return JSONResponse({"error": {"message": "bad key sk-SECRET"}}, self.status)
        base = {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "m"}

        def delta(**d):
            return {**base, "choices": [{"index": 0, "delta": d, "finish_reason": None}]}

        # An empty `choices` list crashed version 1.
        return sse(
            [{**base, "choices": []}, delta(role="assistant"), delta(content="Hi "),
             delta(content="there.")]
        )  # fmt: skip


@pytest.fixture
async def stub():
    stub = Stub()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(stub.app, log_level="error"))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started:  # noqa: ASYNC110
        await asyncio.sleep(0.01)
    stub.url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    yield stub
    server.should_exit = True
    await task


def settings(**kw):
    return Settings(_env_file=None, **kw)


def claude(stub, monkeypatch, **kw):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", stub.url)
    llm = AnthropicLLM(settings(anthropic_api_key="k", **kw))
    llm._client = llm._client.with_options(max_retries=0)
    return llm


def gpt(stub):
    llm = OpenAILLM(settings(openai_base_url=f"{stub.url}/v1"))
    llm._client = llm._client.with_options(max_retries=0)
    return llm


async def collect(llm, system="be kind"):
    return [t async for t in llm.stream(system, ASK)]


async def test_anthropic_request_and_stream(stub, monkeypatch):
    assert await collect(claude(stub, monkeypatch)) == ["Hi ", "there."]  # no thinking text
    sent = stub.requests[0]
    assert sent["system"] == "be kind" and sent["messages"] == ASK
    assert sent["output_config"] == {"effort": "low"}
    assert "temperature" not in sent


async def test_effort_can_be_left_out_for_older_models(stub, monkeypatch):
    await collect(claude(stub, monkeypatch, anthropic_effort="none"))
    assert "output_config" not in stub.requests[0]


async def test_anthropic_refusal(stub, monkeypatch):
    stub.stop_reason = "refusal"
    with pytest.raises(LLMError) as e:
        await collect(claude(stub, monkeypatch))
    assert e.value.code == "llm_declined" and not e.value.retryable


async def test_openai_request_and_stream(stub):
    assert await collect(gpt(stub)) == ["Hi ", "there."]
    assert stub.requests[0]["messages"][0] == {"role": "system", "content": "be kind"}


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [(401, "llm_setup", False), (429, "llm_busy", True), (529, "llm_busy", True)],
)
async def test_provider_errors_are_translated(
    stub, monkeypatch, caplog, provider, status, code, retryable
):
    caplog.set_level(logging.DEBUG)
    stub.status = status
    llm = claude(stub, monkeypatch) if provider == "anthropic" else gpt(stub)
    with pytest.raises(LLMError) as e:
        await collect(ReliableLLM(llm, None, 5))
    assert (e.value.code, e.value.retryable) == (code, retryable)
    assert "SECRET" not in f"{e.value} {e.value.public}"
    assert "SECRET" not in " ".join(r.getMessage() for r in caplog.records if r.name[:4] == "app.")


async def test_an_unreachable_provider_is_retryable():
    llm = OpenAILLM(settings(openai_base_url="http://127.0.0.1:9/v1"))
    llm._client = llm._client.with_options(max_retries=0)
    with pytest.raises(LLMError) as e:
        await collect(llm)
    assert e.value.retryable


class Scripted:
    name = model = "scripted"

    def __init__(self, *steps):
        self.steps, self.closed = steps, False

    async def stream(self, system, messages):
        try:
            for step in self.steps:
                if isinstance(step, Exception):
                    raise step
                if isinstance(step, float):
                    await asyncio.sleep(step)
                else:
                    yield step
        finally:
            self.closed = True


BUSY = LLMError("llm_busy", "busy")


async def test_falls_back_before_the_first_word():
    assert await collect(ReliableLLM(Scripted(BUSY), Scripted("ok"), 1)) == ["ok"]


async def test_falls_back_when_the_first_word_is_too_slow():
    slow = Scripted(5.0, "late")
    assert await collect(ReliableLLM(slow, Scripted("ok"), 0.05)) == ["ok"]
    assert slow.closed


async def test_does_not_switch_models_mid_sentence():
    got = []
    with pytest.raises(LLMError):
        async for t in ReliableLLM(Scripted("half", BUSY), Scripted("other"), 1).stream("", ASK):
            got.append(t)
    assert got == ["half"]


async def test_a_refusal_is_not_shopped_to_another_provider():
    declined = LLMError("llm_declined", "no", retryable=False)
    with pytest.raises(LLMError) as e:
        await collect(ReliableLLM(Scripted(declined), Scripted("ok"), 1))
    assert e.value.code == "llm_declined"


async def test_an_empty_reply_is_an_error():
    with pytest.raises(LLMError):
        await collect(ReliableLLM(Scripted(), None, 1))


@pytest.mark.parametrize(
    ("env", "name"),
    [
        ({}, "mock"),
        ({"openai_api_key": "k"}, "openai"),
        ({"openai_base_url": "http://localhost:11434/v1"}, "openai"),
        ({"openai_api_key": "k", "anthropic_api_key": "k"}, "anthropic"),
        ({"anthropic_api_key": "k", "llm_provider": "mock"}, "mock"),
        ({"anthropic_api_key": "  "}, "mock"),
    ],
)
def test_provider_choice(env, name):
    assert build_llm(settings(**env)).name == name


def test_a_chosen_provider_without_a_key_fails_at_startup():
    # Version 1 quietly served canned replies instead.
    with pytest.raises(ValueError, match="API key"):
        build_llm(settings(llm_provider="anthropic"))


async def test_mock_takes_a_crisis_seriously():
    said = [{"role": "user", "content": "I want to end my life"}]
    text = "".join([t async for t in MockLLM(0, 10_000).stream("", said)])
    assert "Are you thinking about ending your life?" in text
