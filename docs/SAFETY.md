# Care

People may tell this app that they want to die, or that someone is hurting them. It is not
a crisis service. What it can do is notice, take it seriously and put real people within
reach.

## What happens

1. **A phrase matcher** (`safety.py`) reads every message before the model does. It needs
   no network, so it works when the model is down, refuses, or the daily limit is reached.
2. **The model** is told to begin its reply with a hidden marker if anything suggests
   danger. The server removes the marker. This is for the indirect wording that phrases
   can't catch.

Either one shows the crisis lines for `SUPPORT_REGION`. They stay for the rest of the
conversation and can be folded but not dismissed. The model is told to ask directly,
to stay warm and never to discuss methods. Nothing is ever blocked, and nobody is notified.

## How well the matcher works

| Test set | Caught | False alarms |
|---|---|---|
| Messages it was tuned on | 48 of 48 | 0 of 41 |
| Messages it had never seen | **16 of 27** | 0 of 26 |

The second row is the one that counts. An earlier version caught all of its own examples
and 15 of 28 new ones. Widening the patterns took the old set to 100% and left new
messages at about 60%, which is why there is a second layer and not a third round of
patterns.

It still misses, for example, "I have nothing left to live for" and "he put his hands
around my neck".

**The model layer has not been scored.** That needs an API key:

```bash
cd backend
uv run python -m evals.safety           # the matcher
uv run python -m evals.safety --live    # the model, alone and combined with the matcher
```

Run it before relying on this, and again whenever you change the model or the prompt.

The test messages were written by hand for this project. They are not real messages from
people in crisis, and no clinician has reviewed any of this. Someone qualified should,
before it is offered to the public.

## The numbers shown

Checked in December 2026. Check them again before a launch.

- US: 988 Suicide & Crisis Lifeline, Crisis Text Line (HOME to 741741), 911
- UK: Samaritans 116 123, 999
- India: Tele-MANAS 14416, 112
- Anywhere: [findahelpline.com](https://findahelpline.com)
