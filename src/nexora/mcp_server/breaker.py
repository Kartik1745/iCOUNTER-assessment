"""Per-backend circuit breaker: stop hammering a dead dependency, fail fast, retry after a cooldown."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class CircuitBreaker:
    name: str
    failure_threshold: int = 3
    cooldown_s: float = 30.0
    now: Callable[[], float] = field(default=time.monotonic)
    failures: int = 0
    opened_at: float | None = None

    def is_open(self) -> bool:
        """Open = reject calls. After the cooldown the breaker is half-open and lets a trial call through."""
        if self.failures < self.failure_threshold or self.opened_at is None:
            return False
        return (self.now() - self.opened_at) < self.cooldown_s

    def record_failure(self) -> None:
        self.failures += 1
        if self.failures >= self.failure_threshold:
            self.opened_at = self.now()

    def record_success(self) -> None:
        self.failures = 0
        self.opened_at = None
