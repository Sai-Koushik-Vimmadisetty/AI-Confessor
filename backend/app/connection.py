"""One browser tab: its socket, its microphone and the reply in progress.

Three tasks run side by side. One reads messages, so "stop" is acted on even
while a reply is being written. One works through microphone audio. The third,
when there is one, is the current reply.
"""

import asyncio
import hmac
import json
import logging
from dataclasses import dataclass
from time import monotonic
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from . import metrics, protocol
from .config import Settings
from .conversation import SessionStore
from .limits import Limits, TokenBucket
from .llm import LLM, LLMError
from .prompts import system_prompt
from .safety import Concern, screen, support_card
from .speech.engines import Audio, Speech
from .speech.mic import Mic, TurnTaking
from .turn import Turn

log = logging.getLogger(__name__)

_LIMIT_TEXT = {
    "rate_limited": "That's a lot at once. Give it a minute, then try again.",
    "daily_limit": "This server has reached its limit for today. It opens again tomorrow.",
}


@dataclass
class Services:
    settings: Settings
    llm: LLM
    speech: Speech
    sessions: SessionStore
    limits: Limits


class Connection:
    def __init__(self, ws: WebSocket, services: Services, ip: str):
        self._ws = ws
        self._s = services
        self._ip = ip
        self._sending = asyncio.Lock()
        self._tasks: set[asyncio.Task[Any]] = set()

        self._voice_replies = True
        self._turn: Turn | None = None
        self._reply: asyncio.Task[None] | None = None
        # Starting and stopping replies must not interleave: the reader and the
        # microphone can both decide to.
        self._turns = asyncio.Lock()

        self._mic: Mic | None = None
        self._audio: asyncio.Queue[bytes | Mic | None] = asyncio.Queue(maxsize=300)
        # A little over real time, with room for a burst after a network stall.
        self._audio_budget = TokenBucket(
            protocol.MIC_SAMPLE_RATE * 2 * 1.25, protocol.MIC_SAMPLE_RATE * 2 * 10
        )
        self._active_at = monotonic()

    # --- lifecycle ----------------------------------------------------------

    async def run(self) -> None:
        hello = await self._handshake()
        if hello is None:
            return
        self._voice_replies = hello.voice_replies
        self._session, resumed = self._s.sessions.open(hello.resume, self, self._kick)
        try:
            await self._send(
                {
                    "type": "ready",
                    "protocol": protocol.PROTOCOL_VERSION,
                    "session": self._session.token,
                    "resumed": resumed,
                    "history": self._session.conversation.transcript(),
                    "can_retry": self._session.conversation.awaiting_reply,
                }
            )
            if self._session.conversation.concerns:
                await self._show_support()
            self._spawn(self._listen())
            self._spawn(self._watch_idle())
            await self._read()
        except WebSocketDisconnect:
            pass
        finally:
            async with self._turns:
                await self._stop_reply(tell=False)
            for task in list(self._tasks):
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)
            if self._mic:
                await self._mic.close()
            self._s.sessions.leave(self._session, self)

    async def _handshake(self) -> protocol.Hello | None:
        try:
            async with asyncio.timeout(10):
                message = protocol.parse_client_message(await self._ws.receive_text())
        except (TimeoutError, ValidationError, KeyError):
            await self._ws.close(1002, "expected hello")
            return None
        except WebSocketDisconnect:
            return None
        if not isinstance(message, protocol.Hello):
            await self._ws.close(1002, "expected hello")
            return None
        code = self._s.settings.access_code
        given = (message.access_code or "").encode()
        if code and not hmac.compare_digest(given, code.get_secret_value().encode()):
            metrics.REJECTED.labels("access_code").inc()
            await asyncio.sleep(1)  # Slows guessing. Sockets per address are capped too.
            await self._ws.close(protocol.CLOSE_UNAUTHORIZED, "access code needed")
            return None
        return message

    def _kick(self) -> None:
        self._spawn(self._ws.close(protocol.CLOSE_REPLACED, "opened in another tab"))

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _watch_idle(self) -> None:
        limit = self._s.settings.idle_timeout_s
        while (left := self._active_at + limit - monotonic()) > 0:  # noqa: ASYNC110
            await asyncio.sleep(left)
        await self._ws.close(protocol.CLOSE_IDLE, "idle")

    # --- sending --------------------------------------------------------------

    async def _send(self, message: dict[str, Any]) -> None:
        await self._write(text=json.dumps(message, separators=(",", ":"), ensure_ascii=False))

    async def _send_audio(self, header: dict[str, Any], audio: Audio) -> None:
        header = {**header, "format": audio.format, "sample_rate": audio.sample_rate}
        await self._write(data=protocol.encode_audio(header, audio.data))

    async def _write(self, *, text: str | None = None, data: bytes | None = None) -> None:
        async with self._sending:
            try:
                if text is not None:
                    await self._ws.send_text(text)
                elif data is not None:
                    await self._ws.send_bytes(data)
            except (WebSocketDisconnect, RuntimeError):
                pass  # The reader notices the disconnect and cleans up.

    async def _error(self, code: str, message: str) -> None:
        await self._send({"type": "error", "code": code, "message": message})

    # --- reading ---------------------------------------------------------------

    async def _read(self) -> None:
        while True:
            frame = await self._ws.receive()
            if frame["type"] == "websocket.disconnect":
                return
            if (pcm := frame.get("bytes")) is not None:
                self._take_audio(pcm)
                continue
            try:
                message = protocol.parse_client_message(frame.get("text") or "")
            except ValidationError as exc:
                too_long = any(e["type"] == "string_too_long" for e in exc.errors())
                await self._error(
                    "too_long" if too_long else "bad_message",
                    f"Keep it under {protocol.MAX_TEXT_CHARS} characters."
                    if too_long
                    else "That message wasn't understood.",
                )
                continue
            await self._handle(message)

    async def _handle(self, message: protocol.ClientMessage) -> None:
        match message:
            case protocol.Text():
                self._touch()
                await self._say(message.text, metrics.TurnTimer())
            case protocol.Playback():
                self._on_playback(message)
            case protocol.Interrupt():
                async with self._turns:
                    await self._stop_reply()
            case protocol.Retry():
                self._touch()
                async with self._turns:
                    await self._stop_reply()
                    if self._session.conversation.awaiting_reply:
                        await self._start_reply(metrics.TurnTimer())
            case protocol.VoiceStart():
                self._touch()
                await self._start_mic(hands_free=message.mode == "handsfree")
            case protocol.VoiceStop():
                await self._audio.put(None)
            case protocol.Preferences():
                self._voice_replies = message.voice_replies
            case protocol.Erase():
                async with self._turns:
                    await self._stop_reply(tell=False)
                    self._s.sessions.erase(self._session)
                await self._send({"type": "erased"})
            case protocol.Ping():
                await self._send({"type": "pong"})
            case protocol.Hello():
                await self._error("bad_message", "Already connected.")

    def _touch(self) -> None:
        self._active_at = monotonic()

    def _on_playback(self, message: protocol.Playback) -> None:
        if self._turn is None or self._turn.number != message.turn:
            return
        self._turn.played(message.seq)
        if message.done and (self._reply is None or self._reply.done()):
            self._turn = None

    # --- microphone -------------------------------------------------------------

    def _take_audio(self, pcm: bytes) -> None:
        if len(pcm) % 2 or len(pcm) > protocol.MAX_AUDIO_FRAME_BYTES:
            return
        if self._audio_budget.take(len(pcm)) and not self._audio.full():
            self._audio.put_nowait(pcm)

    async def _start_mic(self, *, hands_free: bool) -> None:
        ears = self._s.speech.ears
        if ears is None:
            await self._error("no_voice", "Voice isn't available on this server. You can type.")
            return
        cfg = self._s.settings
        timing = TurnTaking(
            barge_in_ms=cfg.barge_in_ms,
            endpoint_ms=cfg.endpoint_ms,
            endpoint_unfinished_ms=cfg.endpoint_unfinished_ms,
        )
        if not hands_free:
            await self.on_speech_start()
        mic = Mic(self, ears.new_detector(), ears.transcribe, timing, hands_free=hands_free)
        await self._audio.put(mic)

    async def _listen(self) -> None:
        while True:
            item = await self._audio.get()
            try:
                if isinstance(item, Mic):
                    if self._mic:
                        await self._mic.close()
                    self._mic = item
                elif self._mic is None:
                    continue  # Audio that was in flight when the mic turned off.
                elif item is None:
                    mic, self._mic = self._mic, None
                    await mic.finish()
                    await mic.close()
                else:
                    await self._mic.feed(item)
            except Exception as exc:
                log.error("listening failed: %s", type(exc).__name__)
                metrics.SPEECH_FAILURES.labels("stt").inc()
                self._mic = None
                await self._error("voice_failed", "I couldn't hear that. Try again, or type.")
                await self._send({"type": "mic.off"})

    def reply_is_playing(self) -> bool:
        return self._turn is not None and self._turn.is_audible

    async def on_speech_start(self) -> None:
        self._touch()
        async with self._turns:
            await self._stop_reply()
        await self._send({"type": "speech.start"})

    async def on_partial(self, text: str) -> None:
        await self._send({"type": "transcript", "text": text, "final": False})

    async def on_utterance(self, text: str, ended_at: float) -> None:
        await self._send({"type": "transcript", "text": text, "final": True})
        timer = metrics.TurnTimer(started=ended_at)
        timer.mark("transcript")
        if text:
            await self._say(text, timer)
            return
        # It was only noise. If it cut off a reply before a word was heard, carry on.
        async with self._turns:
            if self._turn is None and self._session.conversation.awaiting_reply:
                await self._start_reply(timer)

    # --- replies -------------------------------------------------------------------

    async def _say(self, text: str, timer: metrics.TurnTimer) -> None:
        async with self._turns:
            await self._stop_reply()
            conversation = self._session.conversation
            conversation.add_user(text, self._session.next_turn)
            if found := screen(text):
                conversation.concerns |= found.concerns
                await self._show_support()
            await self._start_reply(timer)

    async def _on_care(self) -> None:
        conversation = self._session.conversation
        if not conversation.concerns:
            conversation.concerns = frozenset({Concern.SENSED})
            await self._show_support()

    async def _show_support(self) -> None:
        metrics.SUPPORT.inc()
        card = support_card(self._s.settings.support_region)
        await self._send({"type": "support", **card})

    async def _start_reply(self, timer: metrics.TurnTimer) -> None:
        """Call with the turns lock held."""
        number = self._session.next_turn
        self._session.next_turn += 1
        if reason := self._s.limits.take_turn(self._ip):
            metrics.REJECTED.labels(reason).inc()
            await self._fail(number, reason, _LIMIT_TEXT[reason], retryable=True)
            return
        self._turn = Turn(
            number,
            timer,
            llm=self._s.llm,
            voice=self._s.speech.voice,
            spoken=self._voice_replies,
            send=self._send,
            send_audio=self._send_audio,
            on_care=self._on_care,
        )
        await self._send({"type": "turn.start", "turn": number, "spoken": self._voice_replies})
        self._reply = self._spawn(self._run_reply(self._turn))

    async def _run_reply(self, turn: Turn) -> None:
        conversation = self._session.conversation
        prompt = system_prompt(self._s.settings.support_region, conversation.concerns)
        try:
            await turn.run(prompt, conversation.for_model())
        except LLMError as exc:
            log.warning("turn failed: %s %s", exc.code, exc)
            # No half-reply is kept, so "try again" answers the same message afresh.
            self._turn = None
            await self._fail(turn.number, exc.code, exc.public, retryable=exc.retryable)
            return
        except Exception as exc:
            log.error("turn crashed: %s", type(exc).__name__)
            self._turn = None
            await self._fail(turn.number, "internal", "Something went wrong here.", retryable=True)
            return
        conversation.set_reply(turn.text, turn.number)
        if not turn.is_audible:
            self._turn = None
        metrics.TURNS.labels("complete").inc()
        log.info("turn complete number=%d ms=%s", turn.number, turn.timer.marks)
        await self._send(
            {
                "type": "turn.done",
                "turn": turn.number,
                "text": turn.text,
                "timings_ms": turn.timer.marks,
            }
        )

    async def _fail(self, turn: int, code: str, message: str, *, retryable: bool) -> None:
        metrics.TURNS.labels("failed").inc()
        await self._send(
            {
                "type": "turn.failed",
                "turn": turn,
                "code": code,
                "message": message,
                "retryable": retryable,
            }
        )

    async def _stop_reply(self, *, tell: bool = True) -> None:
        """Cut the reply short, if there is one. Call with the turns lock held."""
        turn, self._turn = self._turn, None
        if turn is None:
            return
        if self._reply and not self._reply.done():
            self._reply.cancel()
            await asyncio.gather(self._reply, return_exceptions=True)
        received = turn.received()
        self._session.conversation.set_reply(received, turn.number)
        metrics.TURNS.labels("interrupted").inc()
        if tell:
            await self._send({"type": "turn.interrupted", "turn": turn.number, "text": received})
