# Changes

## 2.0

A rebuild of the voice pipeline and the interface. It began with an audit of version 1.
Every item below was reproduced against the old code before it was fixed.

### Bugs in version 1

| What happened | Why | Now |
|---|---|---|
| From the 11th turn on, the model was sent a history that began with its own reply | The window dropped one message at a time, so it cut exchanges in half | History always starts with the person (`conversation.py`) |
| One spoken sentence with a pause showed up twice in the chat | Each Vosk segment and then the whole transcript were both marked final | One final transcript per turn |
| Stop and Reset did nothing until the reply had finished | One loop both read messages and wrote replies | Replies run in their own task and can be cancelled |
| Long replies took longer to start speaking (4.3 s for 8 sentences) | The voice waited for the whole reply | Each sentence is voiced as it is written (1.1 s) |
| One person's audio froze everyone else (0.95 s in a test) | Speech was decoded on the event loop | Speech runs on its own threads |
| `[]`, `5` or `{"text": null}` killed the connection | Messages were used without checking them | Every message is validated |
| Raw provider errors were shown to visitors | The exception text was sent to the page | A plain message to the visitor, and only the error type to the log |
| OpenAI-compatible servers could crash the stream | Chunks with no `choices` were not expected | They are skipped |
| 1.6% of microphone audio was lost at 48 kHz, and high sounds folded into speech | Every third sample was picked, 128 at a time | A filtered resampler that carries its position between blocks |
| 125 socket messages a second while talking | Each 8 ms of audio was its own base64 message | Ten binary frames a second |
| Any website could use the server's API key through a visitor's browser, without limit | No origin check, no limits | Origin check, limits per address and per day, optional access code |
| A dropped connection lost the conversation | No reconnect | Reconnects and resumes |

The first page also promised that "everything you say stays in this session", while
messages went to a model provider and replies to Microsoft. It now says who gets what.

The deploy script could not have worked: it installed `docker-compose-plugin`, which
Ubuntu's own repositories don't have. It also opened SSH and the backend's raw port to
the internet.

### New

- Hands-free conversation with adaptive turn endings, and barge-in
- Local speech both ways: Moonshine and Piper. Vosk and Edge TTS are still options
- Two-layer crisis screening
- A new interface, checked for accessibility
- Fallback to a second model provider
- Prometheus metrics, and the timing of the last reply under Options
- Tests at every level, CI, benchmarks, locked-down containers, a CloudFormation stack

### Changed

- The protocol is new, so version 1 clients can't connect.
- `TTS_ENABLED`, `TTS_VOICE`, `VOSK_*` and `STT_SAMPLE_RATE` are gone. See `.env.example`.
- The default Claude model is `claude-sonnet-5-6`, up from `claude-sonnet-4-6`.
- Choosing a provider without setting its key now stops the server at startup. It used
  to serve scripted replies without saying so.
