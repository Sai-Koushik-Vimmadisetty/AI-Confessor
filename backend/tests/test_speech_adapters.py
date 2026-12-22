"""Model downloads, and the optional engines against stand-ins for their libraries."""

import hashlib
import io
import sys
import tarfile
from types import SimpleNamespace

import numpy as np
import pytest

from app.speech import models
from app.speech.engines import EdgeVoice, SpeechError, Vosk


@pytest.fixture
def archive(tmp_path, monkeypatch):
    """A tiny model archive on disk, registered as if it were a real one."""
    path = tmp_path / "tiny.tar.bz2"
    with tarfile.open(path, "w:bz2") as tar:
        for name in ("tiny/model.onnx", "tiny/test_wavs/a.wav"):
            info = tarfile.TarInfo(name)
            info.size = 4
            tar.addfile(info, io.BytesIO(b"data"))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()

    def register(sha256):
        monkeypatch.setitem(models.ASSETS, "tiny", models.Asset(path.as_uri(), sha256, "tiny"))

    register(digest)
    return SimpleNamespace(path=path, register=register, folder=tmp_path / "models")


def test_a_model_is_downloaded_once(archive):
    target = models.ensure("tiny", archive.folder)
    assert (target / "model.onnx").read_bytes() == b"data"
    assert not (target / "test_wavs").exists()
    archive.path.unlink()
    assert models.ensure("tiny", archive.folder) == target


def test_a_tampered_model_is_refused_and_leaves_nothing_behind(archive):
    archive.register("0" * 64)
    with pytest.raises(RuntimeError, match="checksum"):
        models.ensure("tiny", archive.folder)
    assert list(archive.folder.iterdir()) == []


def test_every_model_but_vosk_is_pinned():
    assert {name for name, asset in models.ASSETS.items() if not asset.sha256} == {"vosk"}


async def test_edge_voice(monkeypatch):
    class Communicate:
        def __init__(self, text, voice):
            self.text = text

        async def stream(self):
            if self.text == "fail":
                raise ConnectionError("403 for this text: fail")
            if self.text != "silent":
                yield {"type": "WordBoundary"}
                yield {"type": "audio", "data": b"mp"}
                yield {"type": "audio", "data": b"3"}

    monkeypatch.setitem(sys.modules, "edge_tts", SimpleNamespace(Communicate=Communicate))
    audio = await EdgeVoice("v").speak("hello")
    assert (audio.format, audio.data) == ("mp3", b"mp3")
    for text in ("fail", "silent"):
        with pytest.raises(SpeechError):
            await EdgeVoice("v").speak(text)


def test_vosk_joins_its_segments(monkeypatch, tmp_path):
    class Recognizer:
        def __init__(self, model, rate):
            assert rate == 16_000

        def AcceptWaveform(self, pcm):
            self.samples = np.frombuffer(pcm, "<i2")
            return True

        def Result(self):
            return '{"text": "i lied"}'

        def FinalResult(self):
            return '{"text": "to him"}'

    fake = SimpleNamespace(
        SetLogLevel=lambda _: None, Model=lambda path: path, KaldiRecognizer=Recognizer
    )
    monkeypatch.setitem(sys.modules, "vosk", fake)
    assert Vosk(tmp_path).transcribe(np.ones(160, dtype=np.float32)) == "i lied to him"
