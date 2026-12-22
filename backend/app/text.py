"""Turning a token stream into speakable sentences."""

import re

# "Dr. Shah" and "e.g. this" are not sentence ends.
_ABBREVIATIONS = frozenset(
    "mr mrs ms dr prof sr jr st vs etc e.g i.e a.m p.m u.s u.k approx dept inc ltd".split()
)
_SENTENCE_END = re.compile(r"[.!?…]+[\"'”’)\]]*(?=\s)|\n+")
_CLAUSE_END = re.compile(r"[,;:—–](?=\s)")

_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_URL = re.compile(r"https?://\S+")
_MARKUP = re.compile(r"[*_`#>~|]+")
_BULLET = re.compile(r"^\s*(?:[-•]|\d+[.)])\s+", re.MULTILINE)
_EMOJI = re.compile("[\U0001f000-\U0001faff\u2600-\u27bf\ufe0f\u200d]+")
_DASH = re.compile(r"\s*[—–]\s*")
_SPACES = re.compile(r"\s+")


class SentenceChunker:
    """Splits streamed text into chunks that sound natural when spoken one by one.

    Joining every chunk gives back exactly the text that was pushed in, so the
    server can later work out which part of a reply the listener heard.
    """

    def __init__(self, first_clause_chars: int = 48, min_chars: int = 12, max_chars: int = 240):
        self._buffer = ""
        self._first = True
        # The opening chunk may end at a comma: speaking sooner beats prosody.
        self._first_clause_chars = first_clause_chars
        self._min_chars = min_chars
        self._max_chars = max_chars

    def push(self, token: str) -> list[str]:
        self._buffer += token
        chunks = []
        while (cut := self._find_cut()) is not None:
            chunks.append(self._buffer[:cut])
            self._buffer = self._buffer[cut:]
            self._first = False
        return chunks

    def flush(self) -> str:
        rest, self._buffer = self._buffer, ""
        return rest

    def _find_cut(self) -> int | None:
        for match in _SENTENCE_END.finditer(self._buffer):
            if self._is_real_end(match):
                return match.end()
        if self._first:
            for match in _CLAUSE_END.finditer(self._buffer):
                if match.end() >= self._first_clause_chars:
                    return match.end()
        if len(self._buffer) > self._max_chars:
            space = self._buffer.rfind(" ", self._min_chars, self._max_chars)
            return space if space > 0 else self._max_chars
        return None

    def _is_real_end(self, match: re.Match[str]) -> bool:
        head = self._buffer[: match.end()].strip()
        if len(head) < self._min_chars:
            return False  # Too short to say alone ("Oh."). Keep it with what follows.
        if match.group().startswith("."):
            before = self._buffer[: match.start()].split()
            word = before[-1].lower().lstrip("(\"'“‘") if before else ""
            if word in _ABBREVIATIONS or (len(word) == 1 and word.isalpha() and word != "i"):
                return False
        return True


def for_speech(text: str) -> str:
    """Drop what a voice should not read out: markdown, links, emoji."""
    text = _LINK.sub(r"\1", text)
    text = _URL.sub("", text)
    text = _BULLET.sub("", text)
    text = _EMOJI.sub("", text)
    text = _MARKUP.sub("", text)
    text = _DASH.sub(", ", text)
    text = _SPACES.sub(" ", text).strip()
    return text if any(c.isalnum() for c in text) else ""


_TRAILING = frozenset(
    "and but or so because if when while that which who the a an to of in on at for with from "
    "my your his her their our is are was were am been i i'm i've it's he she they we "
    "um uh er like just about not very really than then as".split()
)


def sounds_unfinished(transcript: str) -> bool:
    """True when a speaker who paused here is probably still thinking."""
    text = transcript.strip()
    if text.endswith(("...", "…", ",", "-", "—")):
        return True
    words = re.findall(r"[a-z']+", text.lower())
    return bool(words) and words[-1] in _TRAILING
