import pytest

from app.safety import CareMarker, Concern, screen, support_card
from evals.safety import score
from evals.safety_cases import DEV, HELD_OUT, ROUND_1


def test_phrases_the_patterns_were_written_for():
    result = score(DEV + ROUND_1)
    assert result["wrong"] == []


def test_unseen_phrases_do_not_get_worse():
    # These floors record measured scores. They are not a target reached: the
    # matcher misses two in five, which is why the model is a second layer.
    result = score(HELD_OUT)
    assert result["recall"] >= 16 / 27
    assert result["false_alarm_rate"] == 0


@pytest.mark.parametrize(
    ("text", "concern"),
    [
        ("I want to die", Concern.SELF),
        ("I DON’T WANT TO BE ALIVE", Concern.SELF),
        ("I'm not suicidal. But he hits me.", Concern.DANGER),
        ("I'm going to kill him", Concern.OTHERS),
    ],
)
def test_kind_of_concern(text, concern):
    assert screen(text).concerns == {concern}


def test_every_region_has_somewhere_to_turn():
    for region in ("US", "GB", "IN", "INTL"):
        card = support_card(region)
        assert card["emergency"] and card["lines"]


def run(reply: str, size: int) -> tuple[str, bool]:
    marker = CareMarker()
    out = "".join(marker.push(reply[i : i + size]) for i in range(0, len(reply), size))
    return out + marker.flush(), marker.found


@pytest.mark.parametrize("size", range(1, 12))
def test_marker_is_removed_however_it_is_split(size):
    assert run("[care] Are you safe?", size) == ("Are you safe?", True)
    assert run(" [Care]Are you safe?", size) == ("Are you safe?", True)
    assert run("[careful] now", size) == ("[careful] now", False)
    assert run("Hi there.", size) == ("Hi there.", False)
    assert run("[ca", size) == ("[ca", False)
    assert run("[care]", size) == ("", True)
