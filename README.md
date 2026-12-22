# AI Confessor

Say something out loud. It listens, waits until you have finished, and talks back.
You can interrupt it mid-sentence.

![Four phone screens: the start page, listening, replying, and crisis lines](docs/images/phones.png)

- **Conversation, not commands.** Hands-free turn taking that tells a pause from an
  ending, live transcription, and barge-in: talk over a reply and it stops.
- **Your voice stays on the server.** Speech recognition and the voice both run
  locally, on CPU. Only text goes to the language model.
- **Nothing is written down.** No database, no transcripts in logs, no recordings.
  The first screen says exactly who sees what, read from the server's real settings.
- **Care when it matters.** Crisis lines appear as soon as someone sounds in danger,
  even if the language model is down.

## Run it

```bash
docker compose up --build        # then open http://localhost:3000
```

With no key it runs in demo mode: real speech, scripted replies. For real ones, copy
`.env.example` to `.env` and set `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`. Any
OpenAI-compatible server works too, including Ollama, which keeps everything on your
own machine.

Browsers only allow the microphone on `localhost` or https. To put it online with
automatic https, see [aws/README.md](aws/README.md).

## How it works

```mermaid
flowchart LR
    subgraph Browser
        mic[Microphone<br/>16 kHz PCM] 
        play[Player<br/>one sentence at a time]
    end
    subgraph Server
        vad[Silero VAD<br/>is someone talking?]
        stt[Moonshine<br/>speech to text]
        safe[Crisis screen]
        llm[Claude, GPT<br/>or your own model]
        cut[Sentence splitter]
        tts[Piper<br/>text to speech]
    end
    mic -- WebSocket --> vad --> stt --> safe --> llm --> cut --> tts -- WebSocket --> play
    vad -. "you started talking: stop" .-> llm
    play -. "sentence 2 has started" .-> llm
```

Each sentence is voiced while the model is still writing the next one, so the wait
doesn't grow with the length of the reply. The player reports which sentence it is on.
When you interrupt, the server keeps only what you heard, and the model never refers
to something you didn't.

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) covers the design and the reasons behind it.

## Measured

On 2 CPU cores with no GPU. The language model is simulated (first word after 600 ms,
then 40 words a second) so the numbers don't depend on a provider. The speech is real.

**Time from sending a message to the first sound:**

| Reply | Voice the whole reply (version 1) | Voice each sentence (now) |
|---|---|---|
| 1 sentence | 1.1 s | 1.1 s |
| 3 sentences | 2.0 s | 1.1 s |
| 8 sentences | 4.3 s | 1.1 s |

**From your last word to the first sound back, with several people talking at once.**
This includes the 0.7 s it waits to be sure you have finished:

| People | Median | 95th percentile |
|---|---|---|
| 1 | 2.0 s | 2.2 s |
| 4 | 2.0 s | 2.2 s |
| 8 | 2.4 s | 2.9 s |
| 16 | 4.6 s | 8.4 s |

So two cores comfortably serve about eight simultaneous talkers. Run them yourself with
`python -m bench.latency` and `python -m bench.load`.

## Limits

- English only.
- The recognizer is small. It got 3% of words wrong on 100 test sentences spoken by ten
  computer voices. Expect more with real people, accents and noise.
- The crisis screen misses things. Its phrase matcher caught 16 of 27 unseen test
  messages. The language model is a second check, and that layer has not been scored
  yet. See [docs/SAFETY.md](docs/SAFETY.md). This is not a mental health service.
- Tested in Chrome. Safari and Firefox haven't been tried yet.
- Claude and OpenAI are tested against a local stand-in that speaks their wire format,
  not yet with real keys. The Vosk and Edge TTS options haven't been run against the real
  thing since the rebuild.
- One server process. Conversations live in its memory, so a restart ends them.
- Through loudspeakers in an echoing room it may hear itself. Headphones fix that.

## Work on it

```bash
cd backend
uv sync --all-extras
uv run python -m app.speech.models                   # about 200 MB, once
uv run uvicorn --factory app.main:create_app --reload

cd frontend
npm install && npm run dev                           # http://localhost:5173
```

| | |
|---|---|
| `backend/app/connection.py` | One visitor: socket, microphone, current reply |
| `backend/app/turn.py` | One reply: model to sentences to voice |
| `backend/app/speech/mic.py` | Turn taking |
| `backend/app/safety.py` | Crisis screen |
| `frontend/src/client.ts` | The browser's side of the conversation |
| `frontend/src/state.ts` | Everything on screen, as one pure function |

```bash
uv run pytest           # backend: unit tests, and whole conversations over a real socket
npm test                # frontend: unit tests
npm run e2e             # a real browser, with a recorded voice for a microphone
```

## Credits and licences

The code is [MIT](LICENSE). It uses [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)
(Apache-2.0), [Moonshine](https://github.com/moonshine-ai/moonshine) tiny English (MIT),
[Silero VAD](https://github.com/snakers4/silero-vad) (MIT), the Piper voice
`libritts_r` (trained on LibriTTS-R, CC BY 4.0) and the Alegreya typefaces (OFL).
sherpa-onnx 1.13 includes eSpeak NG, which is GPL-3.0. That matters if you distribute
the built image.

Version 1's report and slides are in [docs/v1](docs/v1). What changed since then, and
why, is in [CHANGELOG.md](CHANGELOG.md).
