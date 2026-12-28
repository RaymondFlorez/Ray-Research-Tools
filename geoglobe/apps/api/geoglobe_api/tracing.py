"""Observability (ARCHITECTURE §8, Step 10): replayable traces + span tree + token/cost.

Every NL query records a `Trace`: the ordered tool calls (name, category, error), the
scene patches emitted, flat spans spanning request → agent turns → tools, and
accumulated token usage with a cost estimate. Traces are kept in a bounded store,
an in-memory ring per process by default or a Redis list shared by every API replica when
GEOGLOBE_REDIS_URL is set, and are exposed via GET /traces. An
OpenTelemetry exporter can be attached to `Span` without changing callers.
"""

from __future__ import annotations

import json
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

# Per-model USD price per 1M tokens: (input, output, cache read). Anthropic first-party
# API rates (Claude API pricing, 2026-12). Cache writes (5-minute TTL) cost 1.25x input.
_PRICES: dict[str, tuple[float, float, float]] = {
    "claude-opus-5-6": (4.0, 20.0, 0.20),
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-sonnet-5-6": (2.0, 10.0, 0.10),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),  # cache read assumed at the usual 0.1x
    "claude-opus-4-8": (5.0, 25.0, 0.50),
    "claude-sonnet-4-6": (3.0, 15.0, 0.30),
    "claude-haiku-4-5": (1.0, 5.0, 0.10),
}
_CACHE_WRITE_MULTIPLIER = 1.25


def estimate_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> float:
    """Estimated USD for one response. `input_tokens` is the uncached input, as the API
    reports it; cached input is billed separately. Unknown models count as 0."""
    inp, out, read = _PRICES.get(model, (0.0, 0.0, 0.0))
    return (
        input_tokens * inp
        + output_tokens * out
        + cache_read_tokens * read
        + cache_write_tokens * inp * _CACHE_WRITE_MULTIPLIER
    ) / 1e6


@dataclass
class Span:
    name: str
    start: float
    end: float | None = None
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolCallRecord:
    name: str
    category: str
    input: dict[str, Any]
    is_error: bool


@dataclass
class Trace:
    id: str
    query: str
    started_at: float
    # Who asked (the token's subject). Traces hold the question and tool inputs, so
    # users see only their own; the `traces` scope sees everyone's.
    subject: str | None = None
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    patches: list[dict[str, Any]] = field(default_factory=list)
    spans: list[Span] = field(default_factory=list)
    input_tokens: int = 0  # uncached input
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    finished_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "duration_ms": None
            if self.finished_at is None
            else (self.finished_at - self.started_at) * 1000,
        }


class TraceRecorder:
    """Accumulates one Trace as the agent runs."""

    def __init__(self, query: str, subject: str | None = None) -> None:
        self.trace = Trace(
            id=uuid.uuid4().hex[:12], query=query, started_at=time.time(), subject=subject
        )

    def span(self, name: str, **attributes: Any) -> Span:
        s = Span(name=name, start=time.time(), attributes=dict(attributes))
        self.trace.spans.append(s)
        return s

    @staticmethod
    def end(span: Span) -> None:
        span.end = time.time()

    def record_tool(self, name: str, category: str, args: dict[str, Any], is_error: bool) -> None:
        self.trace.tool_calls.append(ToolCallRecord(name, category, args, is_error))

    def record_patch(self, ops: list[dict[str, Any]]) -> None:
        self.trace.patches.extend(ops)

    def record_usage(
        self,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
    ) -> None:
        self.trace.input_tokens += input_tokens
        self.trace.output_tokens += output_tokens
        self.trace.cache_read_tokens += cache_read_tokens
        self.trace.cache_write_tokens += cache_write_tokens
        self.trace.cost_usd += estimate_cost(
            model, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens
        )

    def finish(self) -> Trace:
        self.trace.finished_at = time.time()
        return self.trace


class TraceStore(Protocol):
    """Bounded store of recent traces, newest first. Values are JSON-ready dicts."""

    def add(self, trace: Trace) -> None: ...
    def list(self) -> list[dict[str, Any]]: ...
    def get(self, trace_id: str) -> dict[str, Any] | None: ...


class InMemoryTraceStore:
    """Per-process ring. With several API replicas each sees only its own traces."""

    def __init__(self, capacity: int = 200) -> None:
        self._traces: deque[Trace] = deque(maxlen=capacity)

    def add(self, trace: Trace) -> None:
        self._traces.append(trace)

    def list(self) -> list[dict[str, Any]]:
        return [t.to_dict() for t in reversed(self._traces)]

    def get(self, trace_id: str) -> dict[str, Any] | None:
        return next((t.to_dict() for t in self._traces if t.id == trace_id), None)


class RedisTraceStore:
    """Fleet-wide ring in a Redis list shared by all API replicas.

    LPUSH + LTRIM run in one MULTI/EXEC, so concurrent writers can't overshoot the bound.
    Lookups scan the (small, bounded) list, so there's no per-trace key to expire."""

    KEY = "geoglobe:traces"

    def __init__(self, client: Any, capacity: int = 200) -> None:
        self._client = client
        self._capacity = capacity

    @classmethod
    def from_url(cls, url: str, capacity: int = 200) -> "RedisTraceStore":  # pragma: no cover
        import redis  # lazy: the offline suite doesn't need the package

        return cls(redis.Redis.from_url(url), capacity)

    def add(self, trace: Trace) -> None:
        pipe = self._client.pipeline(transaction=True)
        pipe.lpush(self.KEY, json.dumps(trace.to_dict()))
        pipe.ltrim(self.KEY, 0, self._capacity - 1)
        pipe.execute()

    def list(self) -> list[dict[str, Any]]:
        return [json.loads(raw) for raw in self._client.lrange(self.KEY, 0, -1)]

    def get(self, trace_id: str) -> dict[str, Any] | None:
        return next((t for t in self.list() if t["id"] == trace_id), None)


def build_trace_store(redis_url: str | None, capacity: int) -> TraceStore:
    if redis_url:
        return RedisTraceStore.from_url(redis_url, capacity)
    return InMemoryTraceStore(capacity)
