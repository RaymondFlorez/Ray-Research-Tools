"""Per-user quotas for agent questions (each one costs model tokens).

Fixed-window counters: `hit(key, limit, window_s)` counts one use in the current window
and says whether it is still within the limit. With Redis the counters are shared by
every API replica; without it each process counts on its own.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Protocol


@dataclass
class QuotaResult:
    allowed: bool
    retry_after_s: int = 0


class QuotaCounter(Protocol):
    def hit(self, key: str, limit: int, window_s: int) -> QuotaResult: ...


def _window(window_s: int, now: float) -> tuple[int, int]:
    """The current window's index and the seconds until it ends."""
    index = int(now // window_s)
    return index, max(1, int((index + 1) * window_s - now))


class InMemoryQuota:
    def __init__(self, clock=time.time) -> None:
        self._clock = clock
        self._counts: dict[tuple[str, int, int], int] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_s: int) -> QuotaResult:
        index, remaining = _window(window_s, self._clock())
        with self._lock:
            # Drop counters from finished windows so memory stays bounded.
            for stale in [k for k in self._counts if k[1] == window_s and k[2] < index]:
                del self._counts[stale]
            slot = (key, window_s, index)
            self._counts[slot] = self._counts.get(slot, 0) + 1
            count = self._counts[slot]
        return QuotaResult(count <= limit, 0 if count <= limit else remaining)


class RedisQuota:  # exercised by tests/test_redis_integration.py
    def __init__(self, url: str, clock=time.time) -> None:
        import redis  # lazy import so the offline suite doesn't need the package

        self._client = redis.Redis.from_url(url)
        self._clock = clock

    def hit(self, key: str, limit: int, window_s: int) -> QuotaResult:
        index, remaining = _window(window_s, self._clock())
        name = f"geoglobe:quota:{window_s}:{index}:{key}"
        pipe = self._client.pipeline()
        pipe.incr(name)
        pipe.expire(name, window_s + 60)
        count = int(pipe.execute()[0])
        return QuotaResult(count <= limit, 0 if count <= limit else remaining)


def build_quota(redis_url: str | None) -> QuotaCounter:
    return RedisQuota(redis_url) if redis_url else InMemoryQuota()


def check_question_quota(
    counter: QuotaCounter, subject: str, per_minute: int, per_day: int
) -> str | None:
    """Count one agent question for `subject`. Returns None if it may go ahead,
    otherwise the message to show. A limit of 0 turns that limit off."""
    for limit, window_s, label in ((per_minute, 60, "minute"), (per_day, 86_400, "day")):
        if limit <= 0:
            continue
        result = counter.hit(f"agent:{subject}", limit, window_s)
        if not result.allowed:
            wait = result.retry_after_s
            when = f"{wait} s" if wait < 120 else f"{round(wait / 60)} min"
            return f"Question limit reached ({limit} per {label}). Try again in {when}."
    return None
