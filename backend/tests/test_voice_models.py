"""The real speech models, end to end. Skipped until they have been downloaded."""

import asyncio
import wave
from pathlib import Path

import numpy as np
import pytest

from app.config import Settings
from app.speech.engines import load_speech
from app.speech.mic import WINDOW, Mic, TurnTaking
from app.speech.models import ASSETS

MODELS = Path(__file__).parent.parent / "models"
RECORDING = Path(__file__).parent.parent.parent / "frontend" / "e2e" / "speech.wav"
SAID = "I told my brother I was fine, but I have been angry with him for months."
pytestmark = [
    pytest.mark.models,
    pytest.mark.skipif(
        not all((MODELS / ASSETS[k].name).exists() for k in ("silero-vad", "moonshine", "piper")),
        reason="run python -m app.speech.models first",
    ),
]


@pytest.fixture(scope="module")
def speech():
    return load_speech(Settings(_env_file=None, speech_model_dir=str(MODELS)))


class Listener:
    def __init__(self):
        self.starts, self.partials, self.heard = 0, [], asyncio.Queue()

    def reply_is_playing(self):
        return False

    async def on_speech_start(self):
        self.starts += 1

    async def on_partial(self, text):
        self.partials.append(text)

    async def on_utterance(self, text, ended_at):
        await self.heard.put(text)


def words(text):
    return "".join(c for c in text.lower() if c.isalpha() or c in " '").split()


def recording(noise):
    """A fixed recording of SAID, optionally in a noisy room. The browser tests use it too."""
    with wave.open(str(RECORDING)) as f:
        pcm = np.frombuffer(f.readframes(f.getnframes()), "<i2").astype(np.float32)
    pcm += np.random.default_rng(0).normal(0, noise, len(pcm))
    return np.clip(pcm, -32768, 32767).astype("<i2").tobytes()


@pytest.mark.parametrize("noise", [0, 150])
async def test_what_is_said_is_what_is_heard(speech, noise):
    listener = Listener()
    mic = Mic(
        listener, speech.ears.new_detector(), speech.ears.transcribe, TurnTaking(), hands_free=True
    )
    pcm = recording(noise)
    for i in range(0, len(pcm), 3200):
        await mic.feed(pcm[i : i + 3200])
        await asyncio.sleep(0.01)
    heard = await asyncio.wait_for(listener.heard.get(), 10)
    assert listener.starts == 1 and listener.partials
    assert len(set(words(SAID)) ^ set(words(heard))) <= 2, heard


async def test_the_voice_makes_speech(speech):
    audio = await speech.voice.speak("I am glad you told me.")
    pcm = np.frombuffer(audio.data, "<i2").astype(np.float32)
    # It varies a little every time, so check that it is speech and not what it says.
    assert 0.7 < len(pcm) / audio.sample_rate < 4
    at = np.arange(0, len(pcm), audio.sample_rate / 16_000)
    samples = (np.interp(at, np.arange(len(pcm)), pcm) / 32768).astype(np.float32)
    detector = speech.ears.new_detector()
    windows = [samples[i : i + WINDOW] for i in range(0, len(samples) - WINDOW, WINDOW)]
    assert sum(detector.is_speech(w) for w in windows) > len(windows) / 2


async def test_a_quiet_room_is_not_speech(speech):
    listener = Listener()
    mic = Mic(
        listener, speech.ears.new_detector(), speech.ears.transcribe, TurnTaking(), hands_free=True
    )
    noise = np.random.default_rng(1).normal(0, 200, 16_000 * 10).astype("<i2").tobytes()
    await mic.feed(noise)
    assert listener.starts == 0
