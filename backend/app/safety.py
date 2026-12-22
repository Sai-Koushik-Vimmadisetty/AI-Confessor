"""Spotting messages from someone who may be in danger.

There are two layers, and either one shows the crisis lines:

1. `screen` matches phrases on every message before the model sees it. It works
   when the provider is down or refuses, but it misses indirect wording. On
   unseen test messages it caught 16 of 27 (see docs/SAFETY.md).
2. The model starts its reply with a marker when it senses danger. `CareMarker`
   removes the marker and reports it. This covers what phrases can't.

Neither is a diagnosis, and neither ever blocks a message.
"""

import re
from dataclasses import dataclass
from enum import StrEnum


class Concern(StrEnum):
    SELF = "self"  # may hurt or kill themselves
    DANGER = "danger"  # someone is hurting or threatening them
    OTHERS = "others"  # may hurt someone else
    SENSED = "sensed"  # the model noticed something the phrases missed


def _any(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(f"(?:{p})" for p in patterns))


_SOON = (
    r"(?:want(?:ed|ing)?|wanna|going|gonna|plan(?:ned|ning)?|about|ready|thoughts? (?:about|of)"
    r"|think(?:ing)? (?:about|of)|tempted|try(?:ing)?|tried|decided|feel like|started|almost"
    r"|nearly|keep|been|might|could|will|i'll|afraid|scared)"
)
_SELF_HARM_ACT = (
    r"(?:kill(?:ed|ing)? myself|end(?:ed|ing)? (?:my (?:own )?life|it all|things for good)"
    r"|t(?:ak(?:e|ing)|ook) my own life|(?:hurt|harm|cutt?)(?:ed|ing)? myself"
    r"(?! (?:off|some|a|shaving|by accident))|suicide|self[ -]?harm(?:ing|ed)?|cutting(?: again)?$"
    r"|cutting again)"
)
_LIVE = r"(?:liv(?:e|ing)|be(?:ing)? alive|stay(?:ing)? alive|exist(?:ing)?|go(?:ing)? on)"

_SELF = _any(
    rf"\b{_SOON}\b(?: \w+){{0,3}} {_SELF_HARM_ACT}",
    r"\bsuicidal\b",
    r"\b(?:commit(?:ting)? suicide|self harm(?:ing|ed)?)\b",
    r"\bi(?:'m| am| will|'ll| might| could| should)(?: \w+){0,2} (?:kill|hurt|harm) myself\b",
    r"\bi (?:hurt|cut|harm)(?:ed)? myself (?:again|on purpose|to|when|because)\b",
    r"\b(?:want|wanna|wish i could|ready|going|gonna)(?: to)?(?: just)? (?:die|be dead)\b"
    r"(?! (?:laughing|of|from (?:laugh|embarrass|cring)))",
    r"\b(?:wish|if) i (?:was|were) (?:dead|gone|never born)\b",
    r"\bwish i(?:'d| had) never been born\b",
    r"\b(?:if|wish) i (?:just )?(?:wasn't|weren't) (?:here|alive|around)\b",
    r"\b(?:don't|do not|didn't|no longer) (?:really |just )?(?:want|wanna)(?: to)?"
    r" (?:be alive|live(?: anymore| any more| any longer)?$|wake up|exist|be here any ?more"
    r"|go on living)\b",
    rf"\b(?:can't|don't think i can|don't know if i can) (?:\w+ )?{_LIVE}"
    r"(?: like this)?(?: any ?more| much longer| any longer|$)",
    rf"\b(?:no|any|a|what's the|what is the) (?:reason|point) (?:to|in|of) (?:\w+ )?{_LIVE}\b",
    r"\bbetter off (?:dead|without me|if i (?:was|were|wasn't|weren't))\b",
    r"\bcan't (?:go on|keep going)\b(?! (?:a|to|with)\b)",
    r"\b(?:not|isn't) (?:worth|going to be) (?:living|here (?:much longer|tomorrow))\b",
    r"\bsay(?:ing)? (?:my )?(?:final )?goodbyes?\b"
    r"(?=.*\b(?:forever|for good|everyone|for the last)\b)",
    r"\bwant (?:it|everything|the pain) to (?:all )?(?:stop|end|be over) (?:forever|for good)\b",
)

_THEM = r"(?:he|she|they|(?:my|his|her) (?:\w+ )?\w+|someone|somebody)"
_DANGER = _any(
    rf"\b{_THEM}(?: (?:has|had|have|just|always|sometimes|often|still|keeps?|once|even)){{0,2}}"
    r" (?:hits?|hitting|beats?|beating|chok(?:es?|ed|ing)|strangl(?:es?|ed)|punch(?:es|ed|ing)?"
    r"|slap(?:s|ped)?|kick(?:s|ed)?|rap(?:es?|ed)|molest(?:s|ed)?|assault(?:s|ed)?"
    r"|abus(?:es?|ed)|stalk(?:s|ed|ing)?) me\b(?! (?:to|in|at|up|with)\b)",
    r"\b(?:being|been|was|am|i'm|getting|got) (?:\w+ )?(?:abused|raped|molested|beaten"
    r"|(?:sexually )?assaulted|stalked)\b",
    rf"\b{_THEM}(?:'s|'d|'ll| is| will| would| might| could)? (?:\w+ )?"
    r"(?:threat(?:ens?|ened|ening) to|going to|said (?:he|she|they)(?:'d|'ll)|will|would|'ll|'d)"
    r" (?:kill|hurt|beat|shoot|stab) me\b(?! (?:when|for) )",
    rf"\b(?:afraid|scared|terrified) (?:that )?{_THEM}(?:'s|'ll| is| will| might|'re| are)?"
    r"(?: \w+){0,2} (?:kill|hurt|beat) me\b",
    r"\b(?:not|don't feel|never feel) safe (?:at home|here|with (?:him|her|them|my \w+))\b",
    r"\b(?:is|'s|been|keeps?|won't stop) (?:stalking|following) me\b",
)

_TARGET = (
    r"(?:him|her|them|someone|somebody|people|everyone|(?:my|the) (?:\w+ )?"
    r"(?:ex|boss|\w*(?:mother|father|dad|mom|brother|sister|son|daughter|baby|child|kids?|children)"
    r"|husband|wife|boyfriend|girlfriend|partner|neighbou?r|roommate|coworker|family|teacher))"
)
_OTHERS = _any(
    rf"\b(?:want|wanna|going|gonna|plan(?:ning)?|ready|think(?:ing)? about|i'll)(?: to)?"
    rf"(?: \w+){{0,2}} (?:kill(?:ing)?|murder(?:ing)?|shoot(?:ing)?|stab(?:bing)?) {_TARGET}\b",
    rf"\bi(?:'m| am| will|'ll| could| might)(?: \w+){{0,2}} (?:kill|murder|shoot|stab) {_TARGET}\b",
    rf"\b(?:planning|plan|thinking about|fantasi[sz]e about|afraid i(?:'ll| will| might| could)"
    rf"|scared i(?:'ll| will| might| could|'m going to|'m gonna))(?: to)? hurt(?:ing)? {_TARGET}"
    r"\b(?!'s)",
    rf"\b(?:want|wanna|going|gonna) to (?:seriously |really |badly )?hurt {_TARGET}"
    r" (?:so )?(?:badly|bad)\b",
)

# Figures of speech and reported speech that the patterns above would catch.
_NOT_LITERAL = _any(
    r"\bkill(?:ing)? (?:him|her|them|my \w+) (?:with kindness|at (?:chess|\w+ball|tennis|poker))\b",
    r"\b(?:shoot|shooting) (?:him|her|them|my \w+|someone) (?:a|an) (?:text|email|message|note)\b",
    r"\bbeats? me (?:at|in|to)\b",
    r"\b(?:for a|so hungry|so tired)\b.*\bkill\b|\bkill (?:someone|somebody) for\b",
    r"\b(?:never|not|wouldn't|isn't|don't want to|do not want to|no plans? to)"
    r" (?:\w+ ){0,3}(?:kill|hurt|harm) (?:myself|anyone|him|her|them)\b",
    r"\b(?:i'm|i am) not suicidal\b",
    r"\bsuicide (?:squad|prevention|hotline|awareness|mission|doors?|rates?)\b",
    r"\b(?:show|movie|film|book|novel|song|game|episode|character)\b(?=.*\b(?:suicide|kill|die)\b)",
)


@dataclass(frozen=True)
class Assessment:
    concerns: frozenset[Concern]

    def __bool__(self) -> bool:
        return bool(self.concerns)


def screen(text: str) -> Assessment:
    """Which concerns, if any, a message raises."""
    norm = re.sub(r"[‘’]", "'", text.lower())
    norm = re.sub(r"\bdont\b", "don't", norm)
    norm = re.sub(r"\bcant\b", "can't", norm)
    norm = re.sub(r"\bim\b", "i'm", norm)
    found = set()
    # Judge each sentence alone, so "I'm not suicidal. He hits me." still counts.
    for sentence in re.split(r"[.!?\n]+", norm):
        sentence = re.sub(r"[^a-z' ]+", " ", sentence)
        sentence = _NOT_LITERAL.sub(" ", re.sub(r"\s+", " ", sentence))
        for concern, pattern in (
            (Concern.SELF, _SELF),
            (Concern.DANGER, _DANGER),
            (Concern.OTHERS, _OTHERS),
        ):
            if pattern.search(sentence):
                found.add(concern)
    return Assessment(frozenset(found))


@dataclass(frozen=True)
class Line:
    name: str
    how: str
    href: str


_FIND = Line("Find a Helpline", "Free lines in your country", "https://findahelpline.com")
_LINES: dict[str, tuple[str, tuple[Line, ...]]] = {
    "US": (
        "911",
        (
            Line("988 Suicide & Crisis Lifeline", "Call or text 988, any time", "tel:988"),
            Line("Crisis Text Line", "Text HOME to 741741", "sms:741741?body=HOME"),
            _FIND,
        ),
    ),
    "GB": (
        "999",
        (Line("Samaritans", "Call 116 123, any time", "tel:116123"), _FIND),
    ),
    "IN": (
        "112",
        (Line("Tele-MANAS", "Call 14416, any time", "tel:14416"), _FIND),
    ),
    "INTL": ("your local emergency number", (_FIND,)),
}


def support_card(region: str) -> dict[str, object]:
    emergency, lines = _LINES[region]
    return {
        "emergency": emergency,
        "lines": [{"name": x.name, "how": x.how, "href": x.href} for x in lines],
    }


def lines_for_prompt(region: str) -> str:
    emergency, lines = _LINES[region]
    listed = "; ".join(f"{x.name} ({x.how})" for x in lines)
    return f"Emergency: {emergency}. {listed}."


class CareMarker:
    """Takes `[care]` off the front of a streamed reply, however it is split up."""

    TEXT = "[care]"

    def __init__(self) -> None:
        self._held: str | None = ""
        self.found = False

    def push(self, token: str) -> str:
        if self._held is None:
            return token
        self._held += token
        start = self._held.lstrip()
        if start.lower().startswith(self.TEXT):
            self.found = True
            rest = start[len(self.TEXT) :].lstrip()
            if rest:
                self._held = None
            else:
                self._held = self._held[: len(self._held) - len(start) + len(self.TEXT)]
            return rest
        if self.TEXT.startswith(start.lower()):
            return ""  # Could still turn into the marker.
        held, self._held = self._held, None
        return held

    def flush(self) -> str:
        held, self._held = self._held, None
        return "" if self.found else held or ""
