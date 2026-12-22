from datetime import date

import pytest

from app.limits import Limits, TokenBucket, origin_allowed


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def test_bucket_refills():
    clock = Clock()
    bucket = TokenBucket(1, 2, clock)
    assert [bucket.take(), bucket.take(), bucket.take()] == [True, True, False]
    clock.now = 1
    assert bucket.take()


def test_sockets_are_capped_per_address_and_overall():
    limits = Limits(3, 2, 10, 0)
    assert [limits.connect("a") for _ in range(3)] == [True, True, False]
    assert limits.connect("b")
    assert not limits.connect("c")
    limits.disconnect("a")
    assert limits.connect("c")


def test_daily_cap_resets_the_next_day():
    day = [date(2026, 1, 1)]
    limits = Limits(10, 10, 100, 2, today=lambda: day[0])
    assert [limits.take_turn("a") for _ in range(3)] == [None, None, "daily_limit"]
    day[0] = date(2026, 1, 2)
    assert limits.take_turn("a") is None


def test_one_address_cannot_use_up_anothers_turns():
    limits = Limits(10, 10, 1, 0, clock=Clock())
    assert limits.take_turn("a") is None
    assert limits.take_turn("a") == "rate_limited"
    assert limits.take_turn("b") is None


def test_idle_addresses_are_forgotten():
    clock = Clock()
    limits = Limits(10_000, 5, 60, 0, clock=clock)
    for i in range(1000):
        limits.connect(str(i))
        limits.take_turn(str(i))
    clock.now = 120
    for i in range(1000):
        limits.disconnect(str(i))
    assert not limits._buckets and not limits._open


@pytest.mark.parametrize(
    ("origin", "host", "ok"),
    [
        ("https://confess.test", "confess.test", True),
        ("http://localhost:3000", "localhost:3000", True),
        ("https://evil.test", "confess.test", False),
        ("https://confess.test.evil.test", "confess.test", False),
        ("https://friend.test", "confess.test", True),
        ("null", "confess.test", False),
        (None, "confess.test", True),
    ],
)
def test_origins(origin, host, ok):
    assert origin_allowed(origin, host, frozenset({"https://friend.test"})) is ok
