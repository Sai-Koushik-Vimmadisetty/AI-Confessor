"""The real speech models, end to end. Skipped until they have been downloaded."""

import asyncio
from pathlib import Path

import numpy as np
import pytest

from app.config import Settings
from app.speech.engines import load_speech
from app.speech.mic import Mic, TurnTaking
from app.speech.models import ASSETS

MODELS = Path(__file__).parent.parent / "models"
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


async def as_microphone(voice, text, noise):
    """Say `text` with the app's own voice, as 16 kHz microphone audio in a noisy room."""
    audio = await voice.speak(text)
    pcm = np.frombuffer(audio.data, "<i2").astype(np.float32)
    at = np.arange(0, len(pcm), audio.sample_rate / 16_000)
    pcm = np.concatenate(
        [np.zeros(8000), np.interp(at, np.arange(len(pcm)), pcm), np.zeros(32_000)]
    )
    pcm += np.random.default_rng(0).normal(0, noise, len(pcm))
    return np.clip(pcm, -32768, 32767).astype("<i2").tobytes()


@pytest.mark.parametrize("noise", [0, 150])
async def test_what_is_said_is_what_is_heard(speech, noise):
    said = "I told my brother I was fine, but I have been angry with him for months."
    listener = Listener()
    mic = Mic(
        listener, speech.ears.new_detector(), speech.ears.transcribe, TurnTaking(), hands_free=True
    )
    pcm = await as_microphone(speech.voice, said, noise)
    for i in range(0, len(pcm), 3200):
        await mic.feed(pcm[i : i + 3200])
        await asyncio.sleep(0.01)
    heard = await asyncio.wait_for(listener.heard.get(), 10)
    wrong = set(words(said)) ^ set(words(heard))
    assert listener.starts == 1 and listener.partials
    assert len(wrong) <= 2, heard


async def test_a_quiet_room_is_not_speech(speech):
    listener = Listener()
    mic = Mic(
        listener, speech.ears.new_detector(), speech.ears.transcribe, TurnTaking(), hands_free=True
    )
    noise = np.random.default_rng(1).normal(0, 200, 16_000 * 10).astype("<i2").tobytes()
    await mic.feed(noise)
    assert listener.starts == 0
