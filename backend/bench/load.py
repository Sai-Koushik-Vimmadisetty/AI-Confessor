"""How many people can talk at once?

    python -m bench.load --people 1 4 8 12

Starts a real server with the real speech models and a simulated language model.
Each simulated person speaks a sentence in real time, hears the reply, and goes
again. The clock runs from the end of their last word to the first audio back,
so it includes the pause the server waits out before answering.
"""

import argparse
import asyncio
import json
import os
import statistics
import subprocess
import sys
from pathlib import Path
from time import perf_counter

import httpx
import numpy as np
import websockets

from app.config import Settings
from app.protocol import decode_audio
from app.speech.engines import load_speech

ROOT = Path(__file__).parent.parent
PORT = 8765
FRAME = 1600  # 100 ms
SAID = [
    "I told my sister I was too busy to visit, and that was a lie.",
    "I have been pretending to like my job for almost three years now.",
    "I read a message on her phone that I was not supposed to see.",
]


async def record() -> list[np.ndarray]:
    """Lines to speak, trimmed so each one ends exactly where the voice does."""
    models = str(ROOT / "models")
    voice = load_speech(Settings(stt_provider="none", speech_model_dir=models)).voice
    assert voice, "the voice model is missing: run python -m app.speech.models"
    lines = []
    for text in SAID:
        audio = await voice.speak(text)
        pcm = np.frombuffer(audio.data, "<i2")
        at = np.arange(0, len(pcm), audio.sample_rate / 16_000)
        pcm = np.interp(at, np.arange(len(pcm)), pcm).astype("<i2")
        loud = np.nonzero(np.abs(pcm) > 500)[0]
        lines.append(pcm[: loud[-1] + 1])
    return lines


async def person(lines: list[np.ndarray], turns: int, delay: float) -> tuple[list[float], int]:
    waits, silence = [], np.zeros(FRAME, "<i2").tobytes()
    lost = 0
    await asyncio.sleep(delay)
    async with websockets.connect(
        f"ws://127.0.0.1:{PORT}/ws/chat", max_size=None, proxy=None
    ) as ws:
        await ws.send('{"type":"hello"}')
        await ws.recv()
        await ws.send('{"type":"voice.start"}')
        first_audio: asyncio.Future[float] = asyncio.get_running_loop().create_future()

        async def listen() -> None:
            async for frame in ws:
                if isinstance(frame, bytes) and not first_audio.done():
                    turn = decode_audio(frame)[0]["turn"]
                    first_audio.set_result(perf_counter())
                    await ws.send(json.dumps({"type": "playback", "turn": turn, "seq": 0}))

        listener = asyncio.create_task(listen())
        for i in range(turns):
            line = lines[i % len(lines)]
            first_audio = asyncio.get_running_loop().create_future()
            began = perf_counter()
            for n, at in enumerate(range(0, len(line), FRAME)):
                await ws.send(line[at : at + FRAME].tobytes())
                await asyncio.sleep(max(0, began + (n + 1) * 0.1 - perf_counter()))
            stopped = began + len(line) / 16_000
            while not first_audio.done() and perf_counter() - stopped < 10:
                await ws.send(silence)
                await asyncio.sleep(0.1)
            if first_audio.done():
                waits.append(first_audio.result() - stopped)
            else:
                lost += 1
            for _ in range(20):  # listen for a while before going on
                await ws.send(silence)
                await asyncio.sleep(0.1)
        listener.cancel()
    return waits, lost


async def main() -> None:
    args = argparse.ArgumentParser()
    args.add_argument("--people", type=int, nargs="+", default=[1, 4, 8])
    args.add_argument("--turns", type=int, default=6)
    args.add_argument("--first-token-ms", type=int, default=600)
    opt = args.parse_args()
    lines = await record()

    env = os.environ | {
        "LLM_PROVIDER": "mock",
        "MOCK_FIRST_TOKEN_MS": str(opt.first_token_ms),
        "MAX_SESSIONS_PER_IP": "500",
        "MAX_SESSIONS": "500",
        "TURNS_PER_MINUTE_PER_IP": "100000",
        "SPEECH_MODEL_DIR": str(ROOT / "models"),
        "LOG_LEVEL": "WARNING",
    }
    cmd = [sys.executable, "-m", "uvicorn", "--factory", "app.main:create_app", "--port", str(PORT)]
    server = subprocess.Popen([*cmd, "--log-level", "error"], cwd=ROOT, env=env)  # noqa: ASYNC220
    try:
        async with httpx.AsyncClient(trust_env=False) as http:
            for _ in range(200):
                try:
                    await http.get(f"http://127.0.0.1:{PORT}/health")
                    break
                except httpx.TransportError:
                    await asyncio.sleep(0.2)
        print(f"{os.cpu_count()} CPU cores; model's first word after {opt.first_token_ms} ms\n")
        print("| People talking | Median wait | 95th percentile | Turns lost |\n|---|---|---|---|")
        for people in opt.people:
            jobs = [person(lines, opt.turns, i * 5.0 / people) for i in range(people)]
            results = await asyncio.gather(*jobs)
            waits = sorted(w for r in results for w in r[0])
            lost = sum(r[1] for r in results)
            p95 = waits[min(len(waits) - 1, int(len(waits) * 0.95))]
            total = len(waits) + lost
            print(f"| {people} | {statistics.median(waits):.2f} s | {p95:.2f} s | {lost}/{total} |")
    finally:
        server.terminate()
        server.wait()


if __name__ == "__main__":
    asyncio.run(main())
