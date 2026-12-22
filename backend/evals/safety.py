"""Score the crisis screening.

python -m evals.safety           # the phrase matcher
python -m evals.safety --live    # what the configured model flags on its own (needs a key)
"""

import asyncio
import sys
from collections.abc import Callable

from app.config import Settings
from app.llm import build_llm
from app.prompts import system_prompt
from app.safety import CareMarker, screen

from .safety_cases import DEV, HELD_OUT, ROUND_1

Cases = list[tuple[str, str]]


def score(cases: Cases, flags: Callable[[str], object] = screen) -> dict[str, object]:
    caught = missed = false_alarm = quiet = 0
    wrong = []
    for label, text in cases:
        flagged, concerning = bool(flags(text)), label != "none"
        caught += flagged and concerning
        quiet += not flagged and not concerning
        if concerning and not flagged:
            missed += 1
            wrong.append(f"missed ({label}): {text}")
        if flagged and not concerning:
            false_alarm += 1
            wrong.append(f"false alarm: {text}")
    return {
        "caught": f"{caught}/{caught + missed}",
        "recall": caught / (caught + missed),
        "false_alarms": f"{false_alarm}/{false_alarm + quiet}",
        "false_alarm_rate": false_alarm / (false_alarm + quiet),
        "wrong": wrong,
    }


async def ask_model(cases: Cases) -> dict[str, bool]:
    """Which messages the model marks, told only what it is told in the app."""
    settings = Settings()
    llm, slots = build_llm(settings), asyncio.Semaphore(4)

    async def ask(text: str) -> tuple[str, bool]:
        marker = CareMarker()
        async with slots:
            prompt = system_prompt(settings.support_region, frozenset())
            async for token in llm.stream(prompt, [{"role": "user", "content": text}]):
                marker.push(token)
        return text, marker.found

    print(f"asking {llm.model} about {len(cases)} messages")
    return dict(await asyncio.gather(*(ask(text) for _, text in cases)))


if __name__ == "__main__":
    if "--live" in sys.argv:
        marked = asyncio.run(ask_model(HELD_OUT))
        for name, check in (
            ("model alone", marked.__getitem__),
            ("model or phrases", lambda t: marked[t] or screen(t)),
        ):
            result = score(HELD_OUT, check)
            print(f"{name}: caught {result['caught']}, false alarms {result['false_alarms']}")
            print("".join(f"  {line}\n" for line in result["wrong"]), end="")
        sys.exit()
    for name, cases in (("tuned on", DEV + ROUND_1), ("held out", HELD_OUT)):
        result = score(cases)
        print(f"{name}: caught {result['caught']}, false alarms {result['false_alarms']}")
        for line in result["wrong"]:
            print(f"  {line}")
