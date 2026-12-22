"""Speech model files: fetched once, checked against a known hash, then used offline.

python -m app.speech.models          # what the current settings need
python -m app.speech.models vosk     # a specific one
"""

import hashlib
import logging
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

_GITHUB = "https://github.com/k2-fsa/sherpa-onnx/releases/download"


@dataclass(frozen=True)
class Asset:
    url: str
    sha256: str | None
    name: str  # the file or folder it leaves in the model directory


ASSETS = {
    "silero-vad": Asset(
        f"{_GITHUB}/asr-models/silero_vad.onnx",
        "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6",
        "silero_vad.onnx",
    ),
    "moonshine": Asset(
        f"{_GITHUB}/asr-models/sherpa-onnx-moonshine-tiny-en-int8.tar.bz2",
        "d5fe6ec4334fef36255b2a4010412cad4c007e33103fec62fb5d17cad88086f2",
        "sherpa-onnx-moonshine-tiny-en-int8",
    ),
    "piper": Asset(
        f"{_GITHUB}/tts-models/vits-piper-en_US-libritts_r-medium.tar.bz2",
        "10dc268f3e371696d721486123e2705a9fc1faa113491979fde4d88dba1f1b1c",
        "vits-piper-en_US-libritts_r-medium",
    ),
    "vosk": Asset(
        "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip",
        None,  # The publisher lists no checksum.
        "vosk-model-small-en-us-0.15",
    ),
}


def ensure(key: str, folder: Path) -> Path:
    """Path to a model, downloading it first if it is missing."""
    asset = ASSETS[key]
    target = folder / asset.name
    if target.exists():
        return target

    folder.mkdir(parents=True, exist_ok=True)
    log.info("downloading %s", asset.name)
    # Work in a scratch folder and move the result into place at the end, so an
    # interrupted download can't leave a half model that looks complete.
    with tempfile.TemporaryDirectory(dir=folder) as scratch:
        archive = Path(scratch) / asset.url.rsplit("/", 1)[1]
        with urllib.request.urlopen(asset.url, timeout=60) as src, archive.open("wb") as dst:  # noqa: S310
            shutil.copyfileobj(src, dst)
        _verify(archive, asset)
        if archive.suffix == ".onnx":
            archive.replace(target)
            return target
        unpacked = Path(scratch) / "unpacked"
        if archive.suffix == ".zip":
            with zipfile.ZipFile(archive) as z:
                z.extractall(unpacked)  # noqa: S202 (zipfile drops absolute and .. paths)
        else:
            with tarfile.open(archive) as t:
                t.extractall(unpacked, filter="data")
        shutil.rmtree(unpacked / asset.name / "test_wavs", ignore_errors=True)
        (unpacked / asset.name).replace(target)
    return target


def _verify(path: Path, asset: Asset) -> None:
    if asset.sha256 is None:
        log.warning("%s has no published checksum, so it was not verified", asset.name)
        return
    with path.open("rb") as f:
        actual = hashlib.file_digest(f, "sha256").hexdigest()
    if actual != asset.sha256:
        raise RuntimeError(f"{asset.name}: checksum mismatch, refusing to use it")


def main() -> None:
    from ..config import Settings

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = Settings()
    wanted = sys.argv[1:]
    if not wanted:
        if settings.stt_provider != "none":
            wanted += ["silero-vad", settings.stt_provider]
        if settings.tts_provider == "piper":
            wanted.append("piper")
    for key in wanted:
        print(f"{key}: {ensure(key, Path(settings.speech_model_dir))}")


if __name__ == "__main__":
    main()
