# Architecture

One Python process serves conversations. Caddy sits in front of it, serves the page and
handles https. There is no database and no queue.

## One visitor

`Connection` runs up to three tasks at once:

1. **The reader** takes messages off the socket. It never waits for a reply to finish,
   which is why Stop works at any moment.
2. **The listener** works through microphone audio in order.
3. **The reply**, when there is one, is a `Turn`.

The reader and the listener can both start or stop a reply, so a lock makes those steps
take turns.

## One reply

```
model   ──"That sounds heavy. What did he"──▶ splitter ──▶ queue ──▶ voice ──▶ browser
             still writing...                  sentence 1            speaking sentence 1
```

The splitter knows that "Dr." doesn't end a sentence, keeps very short sentences with
the next one, and lets the *first* piece end at a comma, because at that moment starting
sooner matters more than rhythm. Joining its pieces always gives back the exact text,
which the next part relies on.

## Interrupting

The hard question is what the model should believe it said.

The page shows a spoken reply one sentence at a time, as each starts playing, and tells
the server. When someone cuts in:

1. The voice detector needs 320 ms of speech, up from 96 ms when nothing is playing, so
   a cough doesn't count.
2. The model's stream is cancelled, which also stops paying for it.
3. The stored reply is cut to the sentences that had started.

The model's memory then matches the listener's. If it was only noise and nothing had been
heard yet, the reply starts again.

## Knowing when someone has finished

A fixed silence is always wrong for somebody. `Mic` starts transcribing after 320 ms of
quiet, while it would be waiting anyway. At 700 ms it looks at the words. "I lied to him."
is finished, so it answers. "I lied to him because" is not, so it waits up to 1.6 s.

It still guesses wrong sometimes. A sentence with a long pause in the middle can sound
finished. So if someone carries on before the answer has started, the answer is dropped,
both halves are joined, and the model replies to the whole thought.

Long monologues are transcribed in pieces cut at a breath, since the recognizer was
trained on short clips and starts inventing words on long ones.

## Decisions

**Conversations live only in memory.** People say private things here. A server that never
stores them can't leak them. The price: a restart ends every conversation, and more than
one process would need sticky routing. Redis would fix both and undo the point.

**Speech runs on this server.** Cloud speech is more accurate and more natural. But it
sends people's voices to another company, costs money per minute and adds a network trip.
Moonshine tiny transcribes at about 0.03 times real time on two cores, and Piper starts a
short sentence in under 100 ms.

**One recognizer for live and final text.** Streaming models give live text for less work.
In a small test (five spoken sentences) the two fast ones got 10% and 24% of words wrong,
and an accurate one needed eight times the CPU. Moonshine got all five right, so it
re-reads the audio so far about twice a second. If the server gets busy, live
text slows down first.

**WebSocket, not WebRTC.** WebRTC copes better with bad networks and has the best echo
cancellation. It also needs relay servers and is much harder to test and to explain. The
browser's own echo cancellation works with a WebSocket too.

**Raw PCM, not a compressed format.** A reply is about 44 KB a second. That is fine on
Wi-Fi and wasteful on a weak mobile signal. Opus is the obvious next step.

**The page is one pure function of events** (`state.ts`), with the browser's awkward parts
kept in `client.ts` and `audio/`. The logic can be tested without a browser, and the
browser tests can stick to what only a browser can show.

## Security

- The model key stays on the server. `/api/config` is the only settings endpoint, and a
  test checks that no secret appears in it.
- Browsers don't apply CORS to WebSockets, so the server checks `Origin` itself.
- Limits: sockets per address, replies per minute per address, replies per day overall.
- The session token is 256 random bits, kept in `sessionStorage`, and never put in a URL.
- Containers run as a normal user with a read-only disk and no Linux capabilities.
- Model files are checked against pinned SHA-256 hashes. Vosk's publisher lists none, so
  that one is not.
- Logs hold timings and error types. A test speaks and types marked words and checks that
  none of them are logged.
