"""The plan → act → observe agent loop (ARCHITECTURE §6.1).

Given a natural-language query, the agent calls tools (scene / data / rag / action / mcp)
through the unified Tool Gateway, looping until it has no more tool calls. It yields a
stream of typed events (assistant text, tool calls, scene patches, done) that the
WebSocket endpoint forwards to the client — and that golden-trace tests assert on.

An Orchestrator is one conversation: follow-up queries see the earlier ones. Each query
can carry a snapshot of the client's scene, so the agent knows which layers exist and
where the camera is. The history is append-only (replayed thinking blocks and the prompt
cache both depend on it); `reset()` starts over.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Literal

from ..tracing import TraceRecorder
from .gateway import ToolGateway
from .llm import AssistantTurn, LLMClient, TextCallback, ToolCall
from .patch_guard import PatchInvalid, validate_patch_ops

SYSTEM_PROMPT = """You are GeoGlobe's map agent. You help users explore geospatial data \
on a 3-D globe by calling tools.

- Use get_catalog / geo_query to discover and inspect datasets before visualizing them.
- Use rag_search for background knowledge and add_annotations to pin passages in place.
- Use geocode to turn a place name into coordinates, then fly_to it.
- Use add_layer to put data on the globe, set_time / update_layer to refine it.
- A user message may start with a <scene> block: the globe as the user sees it right \
now (layers, camera, time, selection). Use it to resolve references like "that layer" \
or "here", and change existing layers by their id instead of adding duplicates.
- After acting, briefly tell the user what you did. Keep replies short."""


@dataclass
class AgentEvent:
    # `text_delta` events carry text as it streams; the turn's `text` event that follows
    # carries the complete text and supersedes them. `progress` is the model's short note
    # before a tool call. `notice` is for the user interface, not part of the reply.
    type: Literal[
        "text_delta",
        "text",
        "progress",
        "tool_use",
        "patch",
        "tool_result",
        "notice",
        "usage",
        "done",
        "error",
    ]
    data: dict[str, Any]


# Stops that end the run with an explanation for the user.
_STOP_NOTICES = {
    "refusal": (
        "\n\nAn automated safety check stopped this response, so nothing more was done. "
        "Try rephrasing the request."
    ),
    "max_tokens": (
        "\n\nThe response was cut off at the output limit before it finished. "
        "Try a narrower request."
    ),
}

MAX_SCENE_CHARS = 6000


def scene_summary(scene: dict[str, Any]) -> str:
    """A compact, size-capped JSON view of the client's Scene State for the prompt:
    what the agent needs to refer to things (ids, sources, camera, time, selection),
    without feature payloads."""

    def layer(raw: Any) -> dict[str, Any]:
        if not isinstance(raw, dict):
            return {}
        out = {k: raw[k] for k in ("id", "type", "source", "visible", "opacity") if k in raw}
        color = (raw.get("encoding") or {}).get("color") if isinstance(raw.get("encoding"), dict) else None
        if isinstance(color, dict):
            out["color"] = {k: color[k] for k in ("field", "scale") if k in color}
        return out

    viewport = scene.get("viewport") if isinstance(scene.get("viewport"), dict) else {}
    selection = scene.get("selection") if isinstance(scene.get("selection"), dict) else None
    annotations = scene.get("annotations") if isinstance(scene.get("annotations"), list) else []
    layers = scene.get("layers") if isinstance(scene.get("layers"), list) else []
    summary: dict[str, Any] = {
        "camera": {
            k: round(v, 3)
            for k, v in viewport.items()
            if k in ("longitude", "latitude", "zoom", "pitch", "bearing") and isinstance(v, int | float)
        },
        "time": scene.get("time"),
        "layers": [layer(lyr) for lyr in layers[:50]],
    }
    if selection:
        ids = selection.get("featureIds") or []
        summary["selection"] = {
            "layerId": selection.get("layerId"),
            "count": len(ids),
            "featureIds": ids[:20],
        }
    if annotations:
        summary["annotations"] = [
            {"id": a.get("id"), "text": str(a.get("text", ""))[:80]}
            for a in annotations[:10]
            if isinstance(a, dict)
        ]
    text = json.dumps(summary, separators=(",", ":"), default=str)
    if len(text) > MAX_SCENE_CHARS:
        summary.pop("annotations", None)
        summary["layers"] = [{k: lyr.get(k) for k in ("id", "type")} for lyr in summary["layers"]]
        text = json.dumps(summary, separators=(",", ":"), default=str)[:MAX_SCENE_CHARS]
    return text


class Orchestrator:
    def __init__(
        self,
        llm: LLMClient,
        gateway: ToolGateway,
        planner_model: str,
        fast_model: str,
        max_turns: int = 12,
        max_context_tokens: int = 200_000,
    ) -> None:
        self._llm = llm
        self._gateway = gateway
        self._planner_model = planner_model
        self._fast_model = fast_model
        self._max_turns = max_turns
        # When a turn's prompt grows past this, the next query starts a fresh conversation.
        self._max_context_tokens = max_context_tokens
        self._tools = gateway.definitions()
        self._system = [{"type": "text", "text": SYSTEM_PROMPT}]
        self._messages: list[dict[str, Any]] = []
        self._last_prompt_tokens = 0

    @property
    def messages(self) -> list[dict[str, Any]]:
        return self._messages

    def reset(self) -> None:
        """Forget the conversation (the next query starts fresh)."""
        self._messages = []
        self._last_prompt_tokens = 0

    def _append_user(self, content: list[dict[str, Any]]) -> None:
        # Keep roles alternating: a run that ended on tool results (turn cap, stop) is
        # followed by more user content in the same message — an append, not an edit.
        if self._messages and self._messages[-1]["role"] == "user":
            self._messages[-1]["content"].extend(content)
        else:
            self._messages.append({"role": "user", "content": content})

    def run(
        self,
        query: str,
        recorder: TraceRecorder | None = None,
        on_text_delta: TextCallback | None = None,
        stop: threading.Event | None = None,
        scene: dict[str, Any] | None = None,
    ) -> Iterator[AgentEvent]:
        """Run the loop for one query, yielding events.

        `scene` is the client's current Scene State. `on_text_delta` receives assistant
        text as it streams (it is called from inside the LLM call, so it cannot be a
        yielded event). Setting `stop` (e.g. when the client disconnects) ends the run
        before the next model call or tool call."""
        if self._messages and self._last_prompt_tokens > self._max_context_tokens:
            self.reset()
            yield AgentEvent(
                "notice",
                {"message": "The conversation got long, so this question starts a new one."},
            )

        self._gateway.begin_request()
        content: list[dict[str, Any]] = []
        if scene:
            content.append({"type": "text", "text": f"<scene>{scene_summary(scene)}</scene>"})
        content.append({"type": "text", "text": query})
        self._append_user(content)
        messages = self._messages
        request_span = recorder.span("agent.request", query=query) if recorder else None

        for turn in range(self._max_turns):
            if stop is not None and stop.is_set():
                break
            model = self._planner_model if turn == 0 else self._fast_model
            turn_span = recorder.span("agent.turn", turn=turn, model=model) if recorder else None
            assistant: AssistantTurn = self._llm.create(
                model=model,
                system=self._system,
                messages=messages,
                tools=self._tools,
                on_text=on_text_delta,
            )
            u = assistant.usage
            self._last_prompt_tokens = (
                u.input_tokens + u.cache_read_input_tokens + u.cache_creation_input_tokens
            )
            if recorder:
                recorder.record_usage(
                    assistant.model or model,
                    u.input_tokens,
                    u.output_tokens,
                    cache_read_tokens=u.cache_read_input_tokens,
                    cache_write_tokens=u.cache_creation_input_tokens,
                )

            if assistant.text:
                yield AgentEvent("text", {"text": assistant.text})

            messages.append({"role": "assistant", "content": assistant.assistant_content})

            notice = _STOP_NOTICES.get(assistant.stop_reason)
            if notice:
                # A declined or truncated turn: its tool calls may be incomplete or must
                # not run. End the run and say why instead of going silent.
                yield AgentEvent("text", {"text": notice})
            # Run tools only when the model stopped *to* call them.
            if notice or assistant.stop_reason != "tool_use" or not assistant.tool_calls:
                # Every tool_use in the history needs a result, or the next query's
                # request is rejected.
                self._close_unrun(assistant.tool_calls, "Not run: the turn was stopped.")
                if recorder and turn_span:
                    recorder.end(turn_span)
                break  # end_turn (or stopped) — the agent is done

            tool_results: list[dict[str, Any]] = []
            for index, call in enumerate(assistant.tool_calls):
                if stop is not None and stop.is_set():
                    tool_results.extend(
                        _error_result(c, "Not run: the user left.")
                        for c in assistant.tool_calls[index:]
                    )
                    break
                if call.note:
                    yield AgentEvent("progress", {"text": call.note})
                yield AgentEvent("tool_use", {"name": call.name, "input": call.input})
                tool_span = recorder.span("tool", tool=call.name) if recorder else None
                result = self._gateway.invoke(call.name, call.input)
                outcome = result.outcome
                if recorder:
                    recorder.record_tool(call.name, result.category, call.input, outcome.is_error)
                    if tool_span:
                        recorder.end(tool_span)

                if outcome.patches:
                    try:
                        # Reject malformed patches server-side (defense in depth; the
                        # client re-validates against the full Scene State schema).
                        validate_patch_ops(outcome.patches)
                        if recorder:
                            recorder.record_patch(outcome.patches)
                        yield AgentEvent("patch", {"ops": outcome.patches})
                    except PatchInvalid as exc:
                        outcome.result = f"{outcome.result} (patch rejected: {exc})"
                        outcome.is_error = True

                if result.category == "scene" or outcome.is_error:
                    yield AgentEvent("tool_result", {"name": call.name, "result": outcome.result})

                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": call.id,
                        "content": outcome.result,
                        "is_error": outcome.is_error,
                    }
                )

            messages.append({"role": "user", "content": tool_results})
            if recorder and turn_span:
                recorder.end(turn_span)

        if recorder:
            if request_span:
                recorder.end(request_span)
            t = recorder.trace
            yield AgentEvent(
                "usage",
                {
                    "input_tokens": t.input_tokens,
                    "output_tokens": t.output_tokens,
                    "cost_usd": round(t.cost_usd, 6),
                    "trace_id": t.id,
                },
            )
        yield AgentEvent("done", {})

    def _close_unrun(self, calls: list[ToolCall], reason: str) -> None:
        if calls:
            self._messages.append(
                {"role": "user", "content": [_error_result(c, reason) for c in calls]}
            )


def _error_result(call: ToolCall, reason: str) -> dict[str, Any]:
    return {"type": "tool_result", "tool_use_id": call.id, "content": reason, "is_error": True}
