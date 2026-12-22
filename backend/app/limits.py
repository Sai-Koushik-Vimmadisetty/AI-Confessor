"""Keeping a public server usable, and its model bill bounded."""

import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime
from urllib.parse import urlsplit


class TokenBucket:
    def __init__(
        self, rate_per_s: float, burst: float, clock: Callable[[], float] = time.monotonic
    ):
        self._rate, self._burst, self._clock = rate_per_s, burst, clock
        self._level, self._at = burst, clock()

    def take(self, amount: float = 1.0) -> bool:
        now = self._clock()
        self._level = min(self._burst, self._level + (now - self._at) * self._rate)
        self._at = now
        if self._level < amount:
            return False
        self._level -= amount
        return True

    @property
    def full(self) -> bool:
        return self._level + (self._clock() - self._at) * self._rate >= self._burst


class Limits:
    def __init__(
        self,
        max_sessions: int,
        max_per_ip: int,
        turns_per_minute: int,
        daily_turns: int,
        clock: Callable[[], float] = time.monotonic,
        today: Callable[[], date] = lambda: datetime.now(UTC).date(),
    ):
        self._max_sessions, self._max_per_ip = max_sessions, max_per_ip
        self._turns_per_minute, self._daily_turns = turns_per_minute, daily_turns
        self._clock, self._today = clock, today
        self._open: Counter[str] = Counter()
        self._buckets: dict[str, TokenBucket] = {}
        self._day, self._used_today = today(), 0

    def connect(self, ip: str) -> bool:
        if self._open.total() >= self._max_sessions or self._open[ip] >= self._max_per_ip:
            return False
        self._open[ip] += 1
        return True

    def disconnect(self, ip: str) -> None:
        self._open[ip] -= 1
        if self._open[ip] <= 0:
            del self._open[ip]
        # Forget idle addresses, so this never grows with every visitor.
        self._buckets = {k: b for k, b in self._buckets.items() if not b.full}

    def take_turn(self, ip: str) -> str | None:
        """None if the turn may run, else the reason it may not."""
        if self._today() != self._day:
            self._day, self._used_today = self._today(), 0
        if self._daily_turns and self._used_today >= self._daily_turns:
            return "daily_limit"
        bucket = self._buckets.setdefault(
            ip, TokenBucket(self._turns_per_minute / 60, self._turns_per_minute, self._clock)
        )
        if not bucket.take():
            return "rate_limited"
        self._used_today += 1
        return None

    @property
    def open_sessions(self) -> int:
        return self._open.total()


def origin_allowed(origin: str | None, host: str | None, allowed: frozenset[str]) -> bool:
    """Browsers don't apply CORS to WebSockets, so the server must check for itself.

    A missing Origin means the client is not a web page, and those can send
    whatever they like anyway. Rate limits and the access code cover them.
    """
    if origin is None:
        return True
    origin = origin.rstrip("/").lower()
    return origin in allowed or (host is not None and urlsplit(origin).netloc == host.lower())
