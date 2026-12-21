"""LLM client boundary.

The orchestrator depends on the `LLMClient` protocol, never on the Anthropic SDK
directly, so the plan-act-observe loop is testable with a scripted client (no API key,
no network). `AnthropicLLMClient` is the production implementation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class Usage:
    input_tokens: int = 0  # uncached input only
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0


@dataclass
class AssistantTurn:
    """One assistant response: text, any tool calls, and the raw content blocks to
    append to the running message history for the next turn."""

    text: str
    tool_calls: list[ToolCall]
    assistant_content: list[dict[str, Any]]
    stop_reason: str = "end_turn"
    usage: Usage = field(default_factory=Usage)
    # The model that actually produced the turn (differs from the requested one when a
    # refusal fallback served it). None means "the requested model".
    model: str | None = None


class LLMClient(Protocol):
    def create(
        self,
        model: str,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> AssistantTurn: ...


REFUSAL_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicLLMClient:
    """Production client (Messages API, manual tool loop in the Orchestrator).

    - Adaptive thinking with an explicit effort: on the current models thinking is always
      on and effort is the depth control (their default is `medium`; set it explicitly).
    - `max_tokens` leaves room for thinking, which counts toward the limit.
    - Prompt-caches the stable prefix (tool definitions + system), ARCHITECTURE §6.1.
    - Server-side refusal fallbacks (`fallbacks: "default"`): if a safety classifier
      declines a turn, the API retries it on a permitted fallback model inside the same
      call. Turn off with GEOGLOBE_AGENT_REFUSAL_FALLBACKS=false.

    Constructed lazily so importing this module never requires the anthropic package.
    `client` lets tests inject a fake SDK client."""

    def __init__(
        self,
        api_key: str | None = None,
        max_tokens: int = 16000,
        effort: str = "medium",
        refusal_fallbacks: bool = True,
        client: Any = None,
    ) -> None:
        if client is None:
            from anthropic import Anthropic  # imported here so tests don't need the SDK

            client = Anthropic(api_key=api_key) if api_key else Anthropic()
        self._client = client
        self._max_tokens = max_tokens
        self._effort = effort
        self._refusal_fallbacks = refusal_fallbacks

    def create(
        self,
        model: str,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> AssistantTurn:
        # Cache the (stable) tool list and system prompt so multi-turn loops are cheap.
        # Both are byte-identical on every turn: the history-editing check that the
        # current models apply to replayed thinking blocks counts any change as an edit.
        cached_tools = [dict(t) for t in tools]
        if cached_tools:
            cached_tools[-1] = {**cached_tools[-1], "cache_control": {"type": "ephemeral"}}
        cached_system = [dict(b) for b in system]
        if cached_system:
            cached_system[-1] = {**cached_system[-1], "cache_control": {"type": "ephemeral"}}

        request: dict[str, Any] = {
            "model": model,
            "max_tokens": self._max_tokens,
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": self._effort},
            "system": cached_system,
            "tools": cached_tools,
            "messages": messages,
        }
        if self._refusal_fallbacks:
            response = self._client.beta.messages.create(
                **request, betas=[REFUSAL_FALLBACK_BETA], fallbacks="default"
            )
        else:
            response = self._client.messages.create(**request)

        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        assistant_content: list[dict[str, Any]] = []
        # Every block goes back unchanged on the next turn (thinking blocks, empty ones
        # included, and `fallback` blocks): the history must stay append-only.
        for block in response.content:
            assistant_content.append(block.model_dump())
            if block.type == "text":
                text_parts.append(block.text)
            elif block.type == "tool_use":
                tool_calls.append(ToolCall(id=block.id, name=block.name, input=dict(block.input)))

        usage = response.usage
        return AssistantTurn(
            text="".join(text_parts),
            tool_calls=tool_calls,
            assistant_content=assistant_content,
            stop_reason=response.stop_reason or "end_turn",
            usage=Usage(
                input_tokens=getattr(usage, "input_tokens", 0) or 0,
                output_tokens=getattr(usage, "output_tokens", 0) or 0,
                cache_read_input_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
                cache_creation_input_tokens=getattr(usage, "cache_creation_input_tokens", 0)
                or 0,
            ),
            model=getattr(response, "model", None),
        )


@dataclass
class ScriptedLLMClient:
    """Test double: returns a preset sequence of AssistantTurns, ignoring inputs."""

    turns: list[AssistantTurn]
    calls: list[dict[str, Any]] = field(default_factory=list)

    def create(
        self,
        model: str,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> AssistantTurn:
        self.calls.append({"model": model, "messages": messages})
        return self.turns[len(self.calls) - 1]
