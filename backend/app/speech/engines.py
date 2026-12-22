"""Speech engines. Imported lazily, so text chat runs without any of them."""

import asyncio
import json
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

import numpy as np

from ..config import Settings
from ..protocol import MIC_SAMPLE_RATE
from .mic import WINDOW, Samples, VoiceDetector
from .models import ensure

log = logging.getLogger(__name__)


class SpeechError(Exception):
    pass


@dataclass(frozen=True)
class Audio:
    format: Literal["pcm_s16le", "mp3"]
    sample_rate: int
    data: bytes


class Voice(Protocol):
    name: str

    async def speak(self, text: str) -> Audio: ...


class Recognizer(Protocol):
    name: str

    def transcribe(self, samples: Samples) -> str: ...


class SileroDetector:
    """Silero VAD. It has memory, so each microphone needs its own."""

    def __init__(self, model: Path, threshold: float):
        import sherpa_onnx

        config = sherpa_onnx.VadModelConfig(
            silero_vad=sherpa_onnx.SileroVadModelConfig(
                model=str(model),
                threshold=threshold,
                # Mic does its own smoothing, so ask for raw decisions.
                min_silence_duration=0.03,
                min_speech_duration=0.03,
                window_size=WINDOW,
            ),
            sample_rate=MIC_SAMPLE_RATE,
        )
        self._model = sherpa_onnx.VadModel.create(config)

    def is_speech(self, window: Samples) -> bool:
        return bool(self._model.is_speech(window))


class Moonshine:
    name = "moonshine-tiny-en"

    def __init__(self, folder: Path, threads: int):
        import sherpa_onnx

        self._model = sherpa_onnx.OfflineRecognizer.from_moonshine(
            preprocessor=str(folder / "preprocess.onnx"),
            encoder=str(folder / "encode.int8.onnx"),
            uncached_decoder=str(folder / "uncached_decode.int8.onnx"),
            cached_decoder=str(folder / "cached_decode.int8.onnx"),
            tokens=str(folder / "tokens.txt"),
            num_threads=threads,
        )

    def transcribe(self, samples: Samples) -> str:
        stream = self._model.create_stream()
        stream.accept_waveform(MIC_SAMPLE_RATE, samples)
        self._model.decode_stream(stream)
        return str(stream.result.text).strip()


class Vosk:
    name = "vosk-small-en-us"

    def __init__(self, folder: Path):
        import vosk

        vosk.SetLogLevel(-1)
        self._vosk = vosk
        self._model = vosk.Model(str(folder))

    def transcribe(self, samples: Samples) -> str:
        recognizer = self._vosk.KaldiRecognizer(self._model, MIC_SAMPLE_RATE)
        pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
        parts = []
        if recognizer.AcceptWaveform(pcm):
            parts.append(json.loads(recognizer.Result()).get("text", ""))
        parts.append(json.loads(recognizer.FinalResult()).get("text", ""))
        return " ".join(p for p in parts if p).strip()


class Piper:
    name = "piper-libritts_r"

    def __init__(self, folder: Path, speaker: int, threads: int):
        import sherpa_onnx

        config = sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                    model=str(folder / "en_US-libritts_r-medium.onnx"),
                    tokens=str(folder / "tokens.txt"),
                    data_dir=str(folder / "espeak-ng-data"),
                ),
                num_threads=threads,
            ),
            max_num_sentences=1,
        )
        self._model: Any = sherpa_onnx.OfflineTts(config)
        self._speaker = speaker
        self._pool = ThreadPoolExecutor(1, thread_name_prefix="tts")

    async def speak(self, text: str) -> Audio:
        return await asyncio.get_running_loop().run_in_executor(self._pool, self._synthesize, text)

    def _synthesize(self, text: str) -> Audio:
        out = self._model.generate(text, sid=self._speaker, speed=1.0)
        if not len(out.samples):
            raise SpeechError("no audio produced")
        samples = np.clip(np.asarray(out.samples, dtype=np.float32), -1, 1)
        return Audio("pcm_s16le", out.sample_rate, (samples * 32767).astype("<i2").tobytes())


class EdgeVoice:
    """Microsoft Edge's read-aloud service. Unofficial, and it sends replies to Microsoft."""

    def __init__(self, voice: str):
        self.name = voice

    async def speak(self, text: str) -> Audio:
        import edge_tts

        chunks = []
        try:
            async with asyncio.timeout(10):
                async for chunk in edge_tts.Communicate(text, self.name).stream():
                    if chunk["type"] == "audio":
                        chunks.append(chunk["data"])
        except Exception as exc:
            raise SpeechError(type(exc).__name__) from exc
        if not chunks:
            raise SpeechError("no audio produced")
        return Audio("mp3", 24_000, b"".join(chunks))


class Ears:
    """The shared recognizer, on its own thread so decoding never stalls the server."""

    def __init__(self, recognizer: Recognizer, new_detector: Callable[[], VoiceDetector]):
        self.name = recognizer.name
        self.new_detector = new_detector
        self._recognizer = recognizer
        self._pool = ThreadPoolExecutor(1, thread_name_prefix="stt")

    async def transcribe(self, samples: Samples) -> str:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._pool, self._recognizer.transcribe, samples)


@dataclass
class Speech:
    ears: Ears | None = None
    voice: Voice | None = None


def load_speech(settings: Settings) -> Speech:
    """Load what is configured. A part that cannot load is logged and left out."""
    speech = Speech()
    folder = Path(settings.speech_model_dir)

    if settings.stt_provider != "none":
        try:
            vad = ensure("silero-vad", folder)
            recognizer: Recognizer
            if settings.stt_provider == "vosk":
                recognizer = Vosk(ensure("vosk", folder))
            else:
                recognizer = Moonshine(ensure("moonshine", folder), settings.stt_threads)
            recognizer.transcribe(np.zeros(MIC_SAMPLE_RATE, dtype=np.float32))  # warm up
            speech.ears = Ears(recognizer, lambda: SileroDetector(vad, settings.vad_threshold))
            log.info("listening with %s", recognizer.name)
        except Exception as exc:
            log.error("voice input is off: %s: %s", type(exc).__name__, exc)

    if settings.tts_provider == "edge":
        speech.voice = EdgeVoice(settings.edge_voice)
    elif settings.tts_provider == "piper":
        try:
            piper = Piper(ensure("piper", folder), settings.piper_speaker, settings.tts_threads)
            piper._synthesize("Ready.")
            speech.voice = piper
            log.info("speaking with %s", piper.name)
        except Exception as exc:
            log.error("server voice is off: %s: %s", type(exc).__name__, exc)
    return speech
