import asyncio
import json
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest
import uvicorn
import websockets

from app.config import Settings
from app.main import create_app
from app.protocol import decode_audio
from app.speech.engines import Audio, Ears, Speech


class ScriptedLLM:
    """Says exactly what a test tells it to, and records what it was asked."""

    name = "scripted"
    model = "scripted-1"

    def __init__(self) -> None:
        self.reply = "First sentence here. Second sentence here. Third sentence here."
        self.gap_s = 0.0
        self.fail_with: Exception | None = None
        self.fail_after = 0
        self.calls: list[tuple[str, list[dict[str, str]]]] = []
        self.cancelled = 0

    async def stream(self, system: str, messages: list[dict[str, str]]):
        self.calls.append((system, messages))
        try:
            for i, word in enumerate(self.reply.split(" ")):
                if self.fail_with and i >= self.fail_after:
                    raise self.fail_with
                await asyncio.sleep(self.gap_s)
                yield word if i == 0 else f" {word}"
        except (asyncio.CancelledError, GeneratorExit):
            self.cancelled += 1
            raise


class FakeVoice:
    name = "fake"

    def __init__(self) -> None:
        self.said: list[str] = []
        self.broken = False

    async def speak(self, text: str) -> Audio:
        if self.broken:
            raise RuntimeError("voice down")
        self.said.append(text)
        return Audio("pcm_s16le", 16_000, b"\x01\x00" * 160)


class LoudnessDetector:
    """Calls anything louder than a whisper speech."""

    def is_speech(self, window) -> bool:
        return bool(abs(window).mean() > 0.05)


class FakeRecognizer:
    name = "fake"

    def __init__(self) -> None:
        self.text = "I broke a promise."

    def transcribe(self, samples) -> str:
        return self.text


class Client:
    def __init__(self, ws: Any):
        self.ws = ws

    async def send(self, **message: Any) -> None:
        await self.ws.send(json.dumps(message))

    async def recv(self) -> dict[str, Any]:
        raw = await asyncio.wait_for(self.ws.recv(), 5)
        if isinstance(raw, bytes):
            header, audio = decode_audio(raw)
            return {"type": "audio", "bytes": len(audio), **header}
        return json.loads(raw)

    async def until(self, *types: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """The first message of one of these types, and everything before it."""
        before = []
        while True:
            message = await self.recv()
            if message["type"] in types:
                return message, before
            before.append(message)

    async def hello(self, **extra: Any) -> dict[str, Any]:
        await self.send(type="hello", **extra)
        return await self.recv()


class Server:
    def __init__(self, url: str, app: Any, llm: ScriptedLLM, voice: FakeVoice, ears: Any):
        self.url, self.app, self.llm, self.voice, self.recognizer = url, app, llm, voice, ears

    @asynccontextmanager
    async def connect(self, **options: Any) -> AsyncIterator[Client]:
        url = self.url.replace("http", "ws") + "/ws/chat"
        async with websockets.connect(url, max_size=None, proxy=None, **options) as ws:
            yield Client(ws)

    @property
    def services(self) -> Any:
        return self.app.state.services


StartServer = Callable[..., Awaitable[Server]]


@pytest.fixture
async def start() -> AsyncIterator[StartServer]:
    """Starts a real server on a free port, with fake speech and a scripted model."""
    running: list[tuple[uvicorn.Server, asyncio.Task[None]]] = []

    async def _start(*, voice: bool = True, **settings: Any) -> Server:
        llm, fake_voice, recognizer = ScriptedLLM(), FakeVoice(), FakeRecognizer()
        speech = (
            Speech(ears=Ears(recognizer, LoudnessDetector), voice=fake_voice) if voice else Speech()
        )
        app = create_app(Settings(_env_file=None, **settings), llm=llm, speech=lambda _: speech)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="on"))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        while not server.started:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
        running.append((server, task))
        return Server(f"http://127.0.0.1:{sock.getsockname()[1]}", app, llm, fake_voice, recognizer)

    yield _start
    for server, task in running:
        server.should_exit = True
        await task


@pytest.fixture(autouse=True)
def _no_real_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL", "LLM_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
