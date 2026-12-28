"""LLM client boundary.

The orchestrator depends on the `LLMClient` protocol, never on the Anthropic SDK
directly, so the plan-act-observe loop is testable with a scripted client (no API key,
no network). `AnthropicLLMClient` is the production implementation.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

# Receives assistant text as it streams in (one delta at a time).
TextCallback = Callable[[str], None]


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]
    # The model's progress update introducing this call ("Found the dataset; adding it
    # as a layer."), when it wrote one. Shown to the user; never sent back as text.
    note: str | None = None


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
        on_text: TextCallback | None = None,
    ) -> AssistantTurn:
        """Run one assistant turn. If `on_text` is given, call it with text deltas as
        they are generated; the returned turn's `text` is still the complete text."""
        ...


REFUSAL_FALLBACK_BETA = "server-side-fallback-2026-07-01"
PROGRESS_UPDATES_BETA = "thinking-display-updates-2026-08-18"
# A progress block standing in for work cut off by max_tokens: not a status to show.
INTERRUPTED_NOTE = "This part of the response was interrupted before it finished."


class AnthropicLLMClient:
    """Production client (Messages API, manual tool loop in the Orchestrator).

    - Adaptive thinking with an explicit effort: on the current models thinking is always
      on and effort is the depth control (their default is `medium`; set it explicitly).
    - `max_tokens` leaves room for thinking, which counts toward the limit.
    - Prompt-caches the stable prefix (tool definitions + system) with explicit markers,
      and the growing conversation with top-level automatic caching, ARCHITECTURE §6.1.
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
        progress_updates: bool = True,
        client: Any = None,
    ) -> None:
        if client is None:
            from anthropic import Anthropic  # imported here so tests don't need the SDK

            client = Anthropic(api_key=api_key) if api_key else Anthropic()
        self._client = client
        self._max_tokens = max_tokens
        self._effort = effort
        self._refusal_fallbacks = refusal_fallbacks
        self._progress_updates = progress_updates

    def create(
        self,
        model: str,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_text: TextCallback | None = None,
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
            # "updates": the short notes the model writes between tool calls come back as
            # text in `thinking` blocks (reasoning stays hidden). With the default
            # "omitted" they are empty, and the chat goes quiet between tool calls.
            "thinking": (
                {"type": "adaptive", "display": "updates"}
                if self._progress_updates
                else {"type": "adaptive"}
            ),
            "output_config": {"effort": self._effort},
            "system": cached_system,
            "tools": cached_tools,
            "messages": messages,
            # Automatic caching for the conversation itself: the breakpoint moves to the
            # end of the history on each request, so a tool loop or a follow-up question
            # reads the earlier turns from cache instead of paying for them again. The
            # explicit marker on the system prompt above keeps the static prefix cached
            # whatever happens in `messages`.
            "cache_control": {"type": "ephemeral"},
        }
        betas: list[str] = []
        if self._refusal_fallbacks:
            betas.append(REFUSAL_FALLBACK_BETA)
            request["fallbacks"] = "default"
        if self._progress_updates:
            betas.append(PROGRESS_UPDATES_BETA)
        if betas:
            request["betas"] = betas
        api = self._client.beta.messages if betas else self._client.messages

        if on_text is None:
            response = api.create(**request)
        else:
            # Stream so the user sees text as it is written; the SDK assembles the
            # complete message, which is what goes into the history.
            with api.stream(**request) as stream:
                for delta in stream.text_stream:
                    on_text(delta)
                response = stream.get_final_message()
        return turn_from_response(response)


def turn_from_response(response: Any) -> AssistantTurn:
    """Convert an SDK Message into an AssistantTurn.

    The history must stay append-only, so blocks go back unchanged on the next turn
    (thinking blocks, empty ones included), serialised with their API field names
    (`to_dict()`: a `fallback` block's `from` field is `from_` in Python).

    The one exception is a mid-output refusal fallback, which only a streamed response
    contains: the declined partial stays in `content` ahead of the last `fallback` block.
    Only its text is continuation context, so thinking and tool_use blocks before that
    boundary are neither replayed nor run; the `fallback` blocks stay where they were.
    """
    blocks = list(response.content)
    boundary = max((i for i, b in enumerate(blocks) if b.type == "fallback"), default=-1)

    text_parts: list[str] = []
    tool_calls: list[ToolCall] = []
    assistant_content: list[dict[str, Any]] = []
    # Under display "updates", a thinking block with text is a progress update; it comes
    # right before the tool_use it introduces. Reasoning blocks stay empty.
    pending_note: str | None = None
    for i, block in enumerate(blocks):
        if i < boundary and block.type not in ("text", "fallback"):
            continue
        assistant_content.append(block.to_dict())
        if block.type == "text":
            text_parts.append(block.text)
        elif block.type == "thinking":
            note = (getattr(block, "thinking", "") or "").strip()
            if note and note != INTERRUPTED_NOTE:
                pending_note = note if pending_note is None else f"{pending_note} {note}"
        elif block.type == "tool_use":
            tool_calls.append(
                ToolCall(id=block.id, name=block.name, input=dict(block.input), note=pending_note)
            )
            pending_note = None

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
            cache_creation_input_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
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
        on_text: TextCallback | None = None,
    ) -> AssistantTurn:
        # A snapshot: the orchestrator keeps appending to the same list.
        self.calls.append({"model": model, "messages": copy.deepcopy(messages)})
        turn = self.turns[len(self.calls) - 1]
        if on_text and turn.text:
            on_text(turn.text)
        return turn
