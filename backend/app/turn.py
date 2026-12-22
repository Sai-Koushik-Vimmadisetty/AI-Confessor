"""One reply: the model writes, and a voice reads each sentence as soon as it is ready."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from .llm import LLM, Messages
from .metrics import SPEECH_FAILURES, TurnTimer
from .safety import CareMarker
from .speech.engines import Audio, Voice
from .text import SentenceChunker, for_speech

log = logging.getLogger(__name__)

SendJson = Callable[[dict[str, Any]], Awaitable[None]]
SendAudio = Callable[[dict[str, Any], Audio], Awaitable[None]]


class Turn:
    def __init__(
        self,
        number: int,
        timer: TurnTimer,
        *,
        llm: LLM,
        voice: Voice | None,
        spoken: bool,
        send: SendJson,
        send_audio: SendAudio,
        on_care: Callable[[], Awaitable[None]],
    ):
        self.number = number
        self.timer = timer
        self.spoken = spoken
        self._llm = llm
        self._voice = voice
        self._send = send
        self._send_audio = send_audio
        self._on_care = on_care
        self._sentences: list[str] = []
        self._text = ""
        self._played = 0

    @property
    def text(self) -> str:
        return self._text.strip()

    @property
    def is_audible(self) -> bool:
        """Something was sent to be played, and the client has not said it finished."""
        return self.spoken and bool(self._sentences)

    def played(self, seq: int) -> None:
        self._played = max(self._played, min(seq + 1, len(self._sentences)))

    def received(self) -> str:
        """The part of the reply that reached the person.

        Spoken replies appear on screen one sentence at a time, as each is read
        out, so what was heard is also all that was seen.
        """
        return "".join(self._sentences[: self._played]).strip() if self.spoken else self.text

    async def run(self, system: str, messages: Messages) -> None:
        tokens = self._tokens(system, messages)
        if not self.spoken:
            async for token in tokens:
                self._text += token
                await self._send({"type": "token", "turn": self.number, "text": token})
            return

        queue: asyncio.Queue[tuple[int, str] | None] = asyncio.Queue()
        speaker = asyncio.create_task(self._speak(queue))
        try:
            chunker = SentenceChunker()
            async for token in tokens:
                self._text += token
                for sentence in chunker.push(token):
                    self._say(sentence, queue)
            if rest := chunker.flush():
                self._say(rest, queue)
            queue.put_nowait(None)
            await speaker
        finally:
            if not speaker.done():
                speaker.cancel()
                await asyncio.gather(speaker, return_exceptions=True)

    async def _tokens(self, system: str, messages: Messages) -> AsyncIterator[str]:
        marker = CareMarker()
        stream = self._llm.stream(system, messages)
        try:
            async for raw in stream:
                self.timer.mark("first_token")
                seen = marker.found
                text = marker.push(raw)
                if marker.found and not seen:
                    await self._on_care()
                if text:
                    yield text
            if rest := marker.flush():
                yield rest
        finally:
            await stream.aclose()

    def _say(self, sentence: str, queue: asyncio.Queue[tuple[int, str] | None]) -> None:
        self.timer.mark("first_sentence")
        self._sentences.append(sentence)
        queue.put_nowait((len(self._sentences) - 1, sentence))

    async def _speak(self, queue: asyncio.Queue[tuple[int, str] | None]) -> None:
        voice = self._voice
        while (item := await queue.get()) is not None:
            seq, sentence = item
            header: dict[str, Any] = {"turn": self.number, "seq": seq, "text": sentence}
            words = for_speech(sentence)
            if voice and words:
                try:
                    audio = await voice.speak(words)
                    self.timer.mark("first_audio")
                    await self._send_audio(header, audio)
                    continue
                except Exception as exc:
                    # Finish this reply with the device's voice, not half and half.
                    voice = None
                    SPEECH_FAILURES.labels("tts").inc()
                    log.warning("voice failed, using the device voice: %s", type(exc).__name__)
            self.timer.mark("first_audio")
            await self._send({"type": "speak", **header, "say": words})
