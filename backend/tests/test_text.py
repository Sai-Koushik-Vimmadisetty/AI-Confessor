import random

import pytest

from app.text import SentenceChunker, for_speech, sounds_unfinished


def chunks(text: str, sizes: random.Random | None = None) -> list[str]:
    chunker, out, i = SentenceChunker(), [], 0
    while i < len(text):
        step = sizes.randint(1, 9) if sizes else 1
        out += chunker.push(text[i : i + step])
        i += step
    rest = chunker.flush()
    return out + ([rest] if rest else [])


def test_splits_into_sentences():
    assert chunks("That sounds heavy. What did he say? Tell me.") == [
        "That sounds heavy.",
        " What did he say?",
        " Tell me.",
    ]


@pytest.mark.parametrize(
    "text",
    ["I talked to Dr. Shah about it today.", "It cost 3.50 at 5 p.m. yesterday, I think."],
)
def test_periods_that_are_not_sentence_ends(text):
    assert chunks(text) == [text]


def test_a_very_short_sentence_is_kept_with_the_next_one():
    assert chunks("Oh. I didn't know that about him.") == ["Oh. I didn't know that about him."]


def test_first_chunk_may_end_at_a_comma_but_later_ones_do_not():
    long = "It sounds like you have been carrying this one alone, and that is a long time to do it"
    out = chunks(f"{long}. {long}.")
    assert out[0].endswith("alone,")
    assert out[-1] == f" {long}."


def test_text_without_punctuation_is_still_split():
    out = chunks("word " * 200)
    assert len(out) > 3
    assert max(map(len, out)) <= 241


def test_nothing_is_lost_however_the_tokens_fall():
    text = (
        "Okay... so, Dr. Lee said “no.” Really?! I paid $3.50 (e.g. for tea).\n\nThen what — "
        "did you go? Mm. " + "a" * 500 + " end"
    )
    for seed in range(200):
        assert "".join(chunks(text, random.Random(seed))) == text  # noqa: S311


@pytest.mark.parametrize(
    ("raw", "spoken"),
    [
        ("**Really** — are you `sure`? 🙂", "Really, are you sure?"),
        ("- one\n- two", "one two"),
        ("See [this page](https://x.test/a) or https://x.test", "See this page or"),
        ("🙂 …", ""),
    ],
)
def test_for_speech(raw, spoken):
    assert for_speech(raw) == spoken


@pytest.mark.parametrize("text", ["I went home and", "because my", "I was, um", "so then..."])
def test_unfinished(text):
    assert sounds_unfinished(text)


@pytest.mark.parametrize("text", ["I lied to my brother.", "He never called me back", "Yes.", ""])
def test_finished(text):
    assert not sounds_unfinished(text)
