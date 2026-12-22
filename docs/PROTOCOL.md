# The `/ws/chat` protocol

Version 2. Text frames are JSON. Binary frames are audio. The definitions are in
[`protocol.py`](../backend/app/protocol.py) and [`protocol.ts`](../frontend/src/protocol.ts).

## From the browser

The first message must be `hello`, within ten seconds.

| Message | Meaning |
|---|---|
| `hello` `{resume?, access_code?, voice_replies}` | Start, or resume with an earlier session token |
| `text` `{text}` | A typed message, up to 4,000 characters |
| `voice.start` `{mode: "handsfree" \| "push"}` | Microphone audio follows |
| `voice.stop` | The microphone is off. In `push` mode this also ends the message |
| `playback` `{turn, seq, done?}` | Sentence `seq` started playing, or the reply finished |
| `interrupt` | Stop the reply |
| `retry` | Answer the last message again |
| `preferences` `{voice_replies}` | Read replies aloud, or not |
| `erase` | Forget everything now |
| `ping` | Keeps proxies from closing a quiet connection |

Binary frames are microphone audio: 16 kHz, 16-bit, mono, little-endian PCM, at most one
second each.

## From the server

| Message | Meaning |
|---|---|
| `ready` `{session, resumed, history, can_retry}` | Connected |
| `speech.start` | Someone began talking |
| `transcript` `{text, final}` | Live text, then exactly one final text per message |
| `turn.start` `{turn, spoken}` | A reply is coming |
| `token` `{turn, text}` | Part of a reply that is not read aloud |
| *(binary)* | A sentence of a spoken reply |
| `speak` `{turn, seq, text, say}` | The server has no voice, so use the device's |
| `turn.done` `{turn, text, timings_ms}` | The whole reply has been sent |
| `turn.interrupted` `{turn, text}` | Cut short. `text` is what got through |
| `turn.failed` `{turn, code, message, retryable}` | No reply. `message` can be shown |
| `support` `{emergency, lines}` | Show people to contact |
| `mic.off` | Listening failed, so the microphone should close |
| `erased`, `pong`, `error` `{code, message}` | |

A spoken sentence is a 4-byte little-endian length, that many bytes of JSON
(`turn`, `seq`, `text`, `format`, `sample_rate`), then the audio. `format` is
`pcm_s16le` or `mp3`.

## Close codes

| Code | Meaning | What the page does |
|---|---|---|
| 4401 | Wrong or missing access code | Asks for it |
| 4403 | This website isn't allowed | Says so |
| 4408 | Quiet for too long | Offers to reconnect |
| 4409 | Opened in another tab | Offers to continue here |
| 4429 | Server or address limit reached | Offers to try again |
| Others | Network trouble | Reconnects by itself |
