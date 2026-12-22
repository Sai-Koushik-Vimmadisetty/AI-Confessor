"""From a stream of microphone audio to finished utterances.

The hard part of a hands-free conversation is knowing when someone is done. A
fixed silence is either too short for people who pause to think or too long for
everyone else. So this transcribes during the pause, while it is waiting anyway:
if the sentence sounds finished the turn ends at the short limit, and if it
trails off ("and then I...") it waits longer.
"""

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import perf_counter
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from ..protocol import MIC_SAMPLE_RATE
from ..text import sounds_unfinished

log = logging.getLogger(__name__)

Samples = NDArray[np.float32]

WINDOW = 512  # samples; what the Silero detector works in
WINDOW_MS = WINDOW * 1000 // MIC_SAMPLE_RATE  # 32 ms


class VoiceDetector(Protocol):
    def is_speech(self, window: Samples) -> bool: ...


@dataclass(frozen=True)
class TurnTaking:
    start_ms: int = 96
    # Silence after which to start transcribing, in case this is the end.
    settle_ms: int = 320
    barge_in_ms: int = 320
    endpoint_ms: int = 700
    endpoint_unfinished_ms: int = 1600
    lead_in_ms: int = 256
    partial_every_ms: int = 600
    # Long monologues are transcribed in pieces, cut at a pause when there is one.
    piece_ms: int = 12_000
    piece_pause_ms: int = 256
    piece_max_ms: int = 24_000
    min_speech_ms: int = 160


class MicListener(Protocol):
    def reply_is_playing(self) -> bool: ...
    async def on_speech_start(self) -> None: ...
    async def on_partial(self, text: str) -> None: ...
    async def on_utterance(self, text: str, ended_at: float) -> None: ...


class Mic:
    """One person's microphone. Feed it PCM in order, from one task."""

    def __init__(
        self,
        listener: MicListener,
        detector: VoiceDetector,
        transcribe: Callable[[Samples], Awaitable[str]],
        timing: TurnTaking,
        *,
        hands_free: bool,
    ):
        self._listener = listener
        self._detector = detector
        self._transcribe = transcribe
        self._t = timing
        self._hands_free = hands_free

        self._leftover = b""
        lead = max(timing.start_ms, timing.barge_in_ms) + timing.lead_in_ms
        self._lead_in: deque[Samples] = deque(maxlen=lead // WINDOW_MS)
        self._speech_run = 0
        self._partial: asyncio.Task[None] | None = None
        self._ending: asyncio.Task[str] | None = None
        self._last_speech_at = perf_counter()
        self._epoch = 0
        self._begin([], speech_ms=0)
        self._active = not hands_free  # Push-to-talk records from the first sample.

    def _begin(self, windows: list[Samples], speech_ms: int) -> None:
        self._active = True
        self._piece: list[Samples] = windows
        self._piece_speech = speech_ms
        self._done_pieces: list[str] = []
        self._silence = 0
        self._since_partial = 0
        self._next_partial = self._t.partial_every_ms
        self._drop_ending()

    async def feed(self, pcm: bytes) -> None:
        data = self._leftover + pcm
        step = WINDOW * 2
        end = len(data) - len(data) % step
        self._leftover = data[end:]
        samples = np.frombuffer(data[:end], dtype="<i2").astype(np.float32) / 32768.0
        for i in range(0, len(samples), WINDOW):
            await self._window(samples[i : i + WINDOW])

    async def finish(self) -> None:
        """Push-to-talk was released, or the mic was turned off mid-sentence."""
        if self._active:
            await self._end(await self._transcribe_so_far())

    async def close(self) -> None:
        self._epoch += 1
        self._drop_ending()
        if self._partial and not self._partial.done():
            self._partial.cancel()
            await asyncio.gather(self._partial, return_exceptions=True)

    async def _window(self, window: Samples) -> None:
        speech = self._detector.is_speech(window)
        if not self._active:
            await self._wait_for_speech(window, speech)
            return

        self._piece.append(window)
        self._since_partial += WINDOW_MS
        if speech:
            self._silence = 0
            self._piece_speech += WINDOW_MS
            self._last_speech_at = perf_counter()
            self._drop_ending()  # They carried on.
        else:
            self._silence += WINDOW_MS

        if self._hands_free and await self._maybe_end():
            return
        await self._maybe_split()
        self._maybe_partial(speech)

    async def _wait_for_speech(self, window: Samples, speech: bool) -> None:
        self._lead_in.append(window)
        # Decay instead of resetting, so one quiet window inside a word is forgiven.
        self._speech_run = self._speech_run + WINDOW_MS if speech else max(0, self._speech_run - 64)
        needed = self._t.barge_in_ms if self._listener.reply_is_playing() else self._t.start_ms
        if self._speech_run < needed:
            return
        self._begin(list(self._lead_in), speech_ms=self._speech_run)
        self._lead_in.clear()
        self._speech_run = 0
        await self._listener.on_speech_start()

    async def _maybe_end(self) -> bool:
        if self._silence >= self._t.settle_ms and self._ending is None:
            self._ending = self._transcribe_so_far()
        if self._silence < self._t.endpoint_ms or self._ending is None:
            return False
        text = await self._ending
        if self._silence < self._t.endpoint_unfinished_ms and sounds_unfinished(text):
            return False
        await self._end(text)
        return True

    def _drop_ending(self) -> None:
        if self._ending:
            self._ending.cancel()
        self._ending = None

    async def _end(self, text: str) -> None:
        self._epoch += 1
        self._active = False
        # They may carry on this very moment, with a word that began before the cut.
        self._lead_in.extend(self._piece[-(self._t.lead_in_ms // WINDOW_MS) :])
        self._piece = []
        self._ending = None
        await self._listener.on_utterance(text, self._last_speech_at)

    async def _maybe_split(self) -> None:
        length = len(self._piece) * WINDOW_MS
        at_pause = length >= self._t.piece_ms and self._silence >= self._t.piece_pause_ms
        if at_pause or length >= self._t.piece_max_ms:
            self._epoch += 1
            self._drop_ending()
            audio = self._speech_in_piece()
            self._piece, self._piece_speech = [], 0
            if audio is not None and (text := await self._transcribe(audio)):
                self._done_pieces.append(text)

    def _maybe_partial(self, speech: bool) -> None:
        busy = self._partial is not None and not self._partial.done()
        if not speech or busy or self._since_partial < self._next_partial:
            return
        self._since_partial = 0
        audio = np.concatenate(self._piece)
        self._partial = asyncio.create_task(self._send_partial(audio, self._epoch))

    async def _send_partial(self, audio: Samples, epoch: int) -> None:
        began = perf_counter()
        try:
            text = await self._transcribe(audio)
        except Exception:
            log.warning("live transcript failed", exc_info=False)
            return
        # Live text is a nicety. On a busy server, spend less time on it.
        took_ms = (perf_counter() - began) * 1000
        self._next_partial = max(self._t.partial_every_ms, round(took_ms * 3))
        if epoch == self._epoch and text:
            await self._listener.on_partial(" ".join([*self._done_pieces, text]))

    def _transcribe_so_far(self) -> asyncio.Task[str]:
        """Starts now, from a snapshot, and leaves the microphone free to carry on."""
        return asyncio.create_task(self._join(list(self._done_pieces), self._speech_in_piece()))

    async def _join(self, done: list[str], audio: Samples | None) -> str:
        if audio is not None:
            done.append(await self._transcribe(audio))
        return " ".join(p for p in done if p).strip()

    def _speech_in_piece(self) -> Samples | None:
        """None for silence and coughs: models invent words when asked about those."""
        if self._piece_speech < self._t.min_speech_ms:
            return None
        return np.concatenate(self._piece)
