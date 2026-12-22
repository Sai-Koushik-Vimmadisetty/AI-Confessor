import asyncio
from time import perf_counter

import numpy as np
import pytest

from app.speech.mic import WINDOW, WINDOW_MS, Mic, TurnTaking

LOUD = (np.ones(WINDOW) * 8000).astype("<i2").tobytes()
QUIET = np.zeros(WINDOW, dtype="<i2").tobytes()


class Detector:
    def is_speech(self, window):
        return bool(window[0] > 0.1)


class Listener:
    def __init__(self):
        self.events, self.playing, self.ended_at = [], False, 0.0

    def reply_is_playing(self):
        return self.playing

    async def on_speech_start(self):
        self.events.append("start")

    async def on_partial(self, text):
        self.events.append(("partial", text))

    async def on_utterance(self, text, ended_at):
        self.events.append(("done", text))
        self.ended_at = ended_at


class Rig:
    def __init__(self, text="I lied to him.", hands_free=True, timing=None):
        self.text, self.heard = text, []
        self.listener = Listener()
        self.mic = Mic(
            self.listener,
            Detector(),
            self.transcribe,
            timing or TurnTaking(),
            hands_free=hands_free,
        )

    async def transcribe(self, samples):
        self.heard.append(len(samples) * 1000 // 16000)
        await asyncio.sleep(0)
        return self.text(len(self.heard)) if callable(self.text) else self.text

    async def play(self, frame, ms):
        for _ in range(ms // WINDOW_MS):
            await self.mic.feed(frame)
            await asyncio.sleep(0)

    @property
    def events(self):
        return [e for e in self.listener.events if e == "start" or e[0] == "done"]


async def test_a_finished_sentence_ends_the_turn_quickly():
    rig = Rig()
    await rig.play(LOUD, 1000)
    await rig.play(QUIET, 640)
    assert rig.events == ["start"]
    await rig.play(QUIET, 128)
    assert rig.events == ["start", ("done", "I lied to him.")]


async def test_a_trailing_sentence_gets_more_time():
    rig = Rig(text="I lied to him because")
    await rig.play(LOUD, 1000)
    await rig.play(QUIET, 1400)
    assert rig.events == ["start"]
    await rig.play(LOUD, 500)  # they go on
    rig.text = "I lied to him because I was scared."
    await rig.play(QUIET, 768)
    assert rig.events == ["start", ("done", "I lied to him because I was scared.")]


async def test_even_a_trailing_sentence_ends_eventually():
    rig = Rig(text="I lied to him because")
    await rig.play(LOUD, 1000)
    await rig.play(QUIET, 1700)
    assert rig.events[-1] == ("done", "I lied to him because")


async def test_a_click_is_not_speech():
    rig = Rig()
    await rig.play(LOUD, 64)
    await rig.play(QUIET, 2000)
    assert rig.events == []


async def test_interrupting_a_reply_takes_more_than_a_cough():
    rig = Rig()
    rig.listener.playing = True
    await rig.play(LOUD, 256)
    await rig.play(QUIET, 500)
    assert rig.events == []
    await rig.play(LOUD, 352)
    assert rig.events == ["start"]


async def test_the_start_of_the_first_word_is_kept():
    rig = Rig()
    await rig.play(QUIET, 1000)
    await rig.play(LOUD, 960)
    await rig.play(QUIET, 768)
    assert rig.heard[-1] >= 960 + 200  # speech plus lead-in


async def test_carrying_on_right_after_the_cut_loses_nothing():
    rig = Rig()
    await rig.play(LOUD, 960)
    await rig.play(QUIET, 704)
    assert rig.events[-1][0] == "done"
    rig.heard.clear()
    await rig.play(LOUD, 480)
    await rig.play(QUIET, 768)
    assert rig.heard[-1] >= 480 + 256 + 320  # speech, lead-in, and the pause so far


async def test_long_monologues_are_transcribed_in_pieces_and_joined():
    rig = Rig(text=lambda n: f"part{n}.")
    rig.mic._t = TurnTaking(partial_every_ms=10**9)
    for _ in range(3):
        await rig.play(LOUD, 12_800)
        await rig.play(QUIET, 288)  # a breath, not the end
    await rig.play(LOUD, 960)
    await rig.play(QUIET, 768)
    assert rig.events == ["start", ("done", "part1. part2. part3. part4.")]
    assert max(rig.heard) < 24_100


async def test_push_to_talk_ignores_pauses_and_ends_on_release():
    rig = Rig(hands_free=False)
    await rig.play(LOUD, 500)
    await rig.play(QUIET, 5000)
    assert rig.events == []
    await rig.mic.finish()
    assert rig.events == [("done", "I lied to him.")]


async def test_push_to_talk_without_speech_hears_nothing():
    rig = Rig(hands_free=False)
    await rig.play(QUIET, 1000)
    await rig.mic.finish()
    assert rig.events == [("done", "")]
    assert rig.heard == []  # silence is never sent to the model


async def test_late_live_text_is_dropped():
    gate = asyncio.Event()
    rig = Rig()

    async def slow(samples):
        if len(samples) < 16000 * 0.95:
            await gate.wait()
            return "stale"
        return "I lied to him."

    rig.mic._transcribe = slow
    await rig.play(LOUD, 960)
    await rig.play(QUIET, 768)
    gate.set()
    await asyncio.sleep(0.01)
    assert ("partial", "stale") not in rig.listener.events


async def test_the_clock_starts_when_they_stop_talking():
    rig = Rig()
    await rig.play(LOUD, 500)
    stopped = perf_counter()
    await asyncio.sleep(0.05)
    await rig.play(QUIET, 768)
    assert rig.listener.ended_at == pytest.approx(stopped, abs=0.02)


async def test_audio_can_arrive_in_any_sizes():
    rig = Rig()
    stream = LOUD * 30 + QUIET * 24
    for i in range(0, len(stream), 334):
        await rig.mic.feed(stream[i : i + 334])
        await asyncio.sleep(0)
    assert rig.events == ["start", ("done", "I lied to him.")]
