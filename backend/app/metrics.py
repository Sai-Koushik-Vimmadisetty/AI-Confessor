"""Prometheus metrics. Counts and timings only, never what anyone said."""

from dataclasses import dataclass, field
from time import perf_counter

from prometheus_client import Counter, Gauge, Histogram

_SECONDS = (0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1, 1.5, 2, 3, 5, 8, 13)

SESSIONS = Gauge("confessor_open_sessions", "Connected clients")
TURNS = Counter("confessor_turns_total", "Turns by how they ended", ["outcome"])
REJECTED = Counter("confessor_rejected_total", "Refused connections and turns", ["reason"])
SUPPORT = Counter("confessor_support_shown_total", "Times the crisis lines were shown")
SPEECH_FAILURES = Counter("confessor_speech_failures_total", "Speech engine errors", ["stage"])
STAGE = Histogram(
    "confessor_stage_seconds", "Time from the start of a turn", ["stage"], buckets=_SECONDS
)


@dataclass
class TurnTimer:
    """Milliseconds from the moment the person finished to each milestone."""

    started: float = field(default_factory=perf_counter)
    marks: dict[str, int] = field(default_factory=dict)

    def mark(self, stage: str) -> None:
        if stage not in self.marks:
            elapsed = perf_counter() - self.started
            self.marks[stage] = round(elapsed * 1000)
            STAGE.labels(stage).observe(elapsed)
