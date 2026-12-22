"""How long until you hear something?

    python -m bench.latency

Compares two ways of voicing the same streamed reply: waiting for all of it and
making one audio file (what version 1 did), and voicing each sentence as it is
written. The model is simulated, so results don't depend on a provider's mood.
The voice is real.
"""

import argparse
import asyncio
import statistics
from collections.abc import AsyncGenerator
from pathlib import Path
from time import perf_counter

from app.config import Settings
from app.metrics import TurnTimer
from app.speech.engines import Voice, load_speech
from app.text import for_speech
from app.turn import Turn

SENTENCES = [
    "That sounds like a lot to have carried on your own.",
    "You knew it was wrong, and you did it anyway because you were scared.",
    "Both of those things can be true.",
    "What do you think he would say if you told him tonight?",
    "He might be angry, and he would have a right to be.",
    "But he would also finally know what has been going on with you.",
    "You don't have to have the perfect words.",
    "You could start with the part you just told me.",
]


class SimulatedModel:
    name = model = "simulated"

    def __init__(self, reply: str, first_token_s: float, words_per_s: float):
        self._words = reply.split(" ")
        self._first, self._gap = first_token_s, 1 / words_per_s

    async def stream(self, system: str, messages: list[dict[str, str]]) -> AsyncGenerator[str]:
        await asyncio.sleep(self._first)
        for i, word in enumerate(self._words):
            if i:
                await asyncio.sleep(self._gap)
            yield word if i == 0 else f" {word}"


async def whole_reply(model: SimulatedModel, voice: Voice) -> float:
    began = perf_counter()
    text = "".join([t async for t in model.stream("", [])])
    await voice.speak(for_speech(text))
    return perf_counter() - began


async def by_sentence(model: SimulatedModel, voice: Voice) -> float:
    began, first = perf_counter(), 0.0

    async def send(_: object) -> None: ...

    async def send_audio(*_: object) -> None:
        nonlocal first
        first = first or perf_counter() - began

    async def on_care() -> None: ...

    await Turn(
        1, TurnTimer(), llm=model, voice=voice, spoken=True,
        send=send, send_audio=send_audio, on_care=on_care,
    ).run("", [])  # fmt: skip
    return first


async def main() -> None:
    args = argparse.ArgumentParser()
    args.add_argument("--runs", type=int, default=10)
    args.add_argument("--first-token-ms", type=float, default=600)
    args.add_argument("--words-per-second", type=float, default=40)
    opt = args.parse_args()

    models = str(Path(__file__).parent.parent / "models")
    voice = load_speech(Settings(stt_provider="none", speech_model_dir=models)).voice
    assert voice, "the voice model is missing: run python -m app.speech.models"

    print(f"model: first word {opt.first_token_ms:.0f} ms, then {opt.words_per_second:.0f} words/s")
    print(f"voice: {voice.name}; median of {opt.runs} runs\n")
    print("| Reply | Whole reply | By sentence | Sooner by |\n|---|---|---|---|")
    for count in (1, 3, 8):
        reply = " ".join(SENTENCES[:count])
        model = SimulatedModel(reply, opt.first_token_ms / 1000, opt.words_per_second)
        old = statistics.median([await whole_reply(model, voice) for _ in range(opt.runs)])
        new = statistics.median([await by_sentence(model, voice) for _ in range(opt.runs)])
        label = f"{count} sentence{'s' if count > 1 else ''}, {len(reply.split())} words"
        print(f"| {label} | {old:.2f} s | {new:.2f} s | {(old - new) * 1000:.0f} ms |")


if __name__ == "__main__":
    asyncio.run(main())
