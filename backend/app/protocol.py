"""The /ws/chat wire format.

Text frames carry JSON control messages. Binary frames carry audio:

  client -> server   raw PCM, 16 kHz, 16-bit, mono, little-endian
  server -> client   uint32 header length (LE) + JSON header + audio bytes

See docs/PROTOCOL.md for the full message list.
"""

import json
import struct
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

PROTOCOL_VERSION = 2
MIC_SAMPLE_RATE = 16_000
MAX_TEXT_CHARS = 4000
MAX_AUDIO_FRAME_BYTES = 32_000  # one second

# WebSocket close codes the client treats specially.
CLOSE_BAD_ORIGIN = 4403
CLOSE_UNAUTHORIZED = 4401
CLOSE_REPLACED = 4409
CLOSE_BUSY = 4429
CLOSE_IDLE = 4408


class _Msg(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class Hello(_Msg):
    type: Literal["hello"]
    resume: str | None = Field(None, max_length=128)
    access_code: str | None = Field(None, max_length=256)
    voice_replies: bool = True


class Text(_Msg):
    type: Literal["text"]
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)


class VoiceStart(_Msg):
    type: Literal["voice.start"]
    mode: Literal["handsfree", "push"] = "handsfree"


class VoiceStop(_Msg):
    type: Literal["voice.stop"]


class Interrupt(_Msg):
    type: Literal["interrupt"]


class Retry(_Msg):
    type: Literal["retry"]


class Playback(_Msg):
    """The client started playing sentence `seq`, or finished the whole reply."""

    type: Literal["playback"]
    turn: int = Field(ge=0)
    seq: int = Field(ge=0)
    done: bool = False


class Preferences(_Msg):
    type: Literal["preferences"]
    voice_replies: bool


class Erase(_Msg):
    type: Literal["erase"]


class Ping(_Msg):
    type: Literal["ping"]


ClientMessage = Annotated[
    Hello
    | Text
    | VoiceStart
    | VoiceStop
    | Interrupt
    | Retry
    | Playback
    | Preferences
    | Erase
    | Ping,
    Field(discriminator="type"),
]

_adapter: TypeAdapter[ClientMessage] = TypeAdapter(ClientMessage)


def parse_client_message(raw: str) -> ClientMessage:
    """Raises pydantic.ValidationError for anything malformed."""
    return _adapter.validate_json(raw)


def encode_audio(header: dict[str, Any], audio: bytes) -> bytes:
    head = json.dumps(header, separators=(",", ":")).encode()
    return struct.pack("<I", len(head)) + head + audio


def decode_audio(frame: bytes) -> tuple[dict[str, Any], bytes]:
    (size,) = struct.unpack_from("<I", frame)
    header: dict[str, Any] = json.loads(frame[4 : 4 + size])
    return header, frame[4 + size :]
