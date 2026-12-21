"""The production LLM client's request shape and the loop's handling of stop reasons,
checked against a fake SDK client (no network, no key)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from geoglobe_api.agent.gateway import build_gateway
from geoglobe_api.agent.llm import (
    REFUSAL_FALLBACK_BETA,
    AnthropicLLMClient,
    AssistantTurn,
    ScriptedLLMClient,
    ToolCall,
    Usage,
)
from geoglobe_api.agent.orchestrator import Orchestrator
from geoglobe_api.repository import InMemoryRepository
from geoglobe_api.tracing import TraceRecorder, estimate_cost


class _Block(SimpleNamespace):
    def model_dump(self) -> dict[str, Any]:
        return dict(vars(self))


def _response(**overrides: Any) -> SimpleNamespace:
    base = {
        "content": [
            _Block(type="thinking", thinking="", signature="sig"),  # empty by default
            _Block(type="text", text="Flying there."),
            _Block(type="tool_use", id="t1", name="fly_to", input={"longitude": 1, "latitude": 2}),
        ],
        "stop_reason": "tool_use",
        "model": "claude-opus-5-6",
        "usage": SimpleNamespace(
            input_tokens=100,
            output_tokens=20,
            cache_read_input_tokens=5000,
            cache_creation_input_tokens=None,
        ),
    }
    return SimpleNamespace(**{**base, **overrides})


class _FakeMessages:
    def __init__(self, response: SimpleNamespace) -> None:
        self.calls: list[dict[str, Any]] = []
        self._response = response

    def create(self, **kwargs: Any) -> SimpleNamespace:
        self.calls.append(kwargs)
        return self._response


def _fake_sdk(response: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(
        messages=_FakeMessages(response),
        beta=SimpleNamespace(messages=_FakeMessages(response)),
    )


SYSTEM = [{"type": "text", "text": "You drive a globe."}]
TOOLS = [{"name": "fly_to", "description": "Move the camera", "input_schema": {"type": "object"}}]
MESSAGES = [{"role": "user", "content": "fly to Tokyo"}]


def test_request_uses_adaptive_thinking_explicit_effort_and_fallbacks():
    sdk = _fake_sdk(_response())
    client = AnthropicLLMClient(client=sdk, effort="high")
    turn = client.create(model="claude-opus-5-6", system=SYSTEM, messages=MESSAGES, tools=TOOLS)

    assert not sdk.messages.calls  # fallbacks need the beta endpoint
    (req,) = sdk.beta.messages.calls
    assert req["model"] == "claude-opus-5-6"
    assert req["thinking"] == {"type": "adaptive"}
    assert req["output_config"] == {"effort": "high"}
    assert req["max_tokens"] == 16000
    assert req["betas"] == [REFUSAL_FALLBACK_BETA] and req["fallbacks"] == "default"
    # Rejected by the current models: never sent.
    for banned in ("temperature", "top_p", "top_k", "tool_choice"):
        assert banned not in req
    # The stable prefix is cached; the caller's lists are not mutated.
    assert req["tools"][-1]["cache_control"] == {"type": "ephemeral"}
    assert req["system"][-1]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in TOOLS[-1] and "cache_control" not in SYSTEM[-1]

    # Every block (the empty thinking block included) is kept for the next turn.
    assert [b["type"] for b in turn.assistant_content] == ["thinking", "text", "tool_use"]
    assert turn.tool_calls[0].name == "fly_to"
    assert turn.usage == Usage(100, 20, cache_read_input_tokens=5000, cache_creation_input_tokens=0)
    assert turn.model == "claude-opus-5-6"


def test_fallbacks_can_be_turned_off():
    sdk = _fake_sdk(_response())
    AnthropicLLMClient(client=sdk, refusal_fallbacks=False).create(
        model="claude-sonnet-5-6", system=SYSTEM, messages=MESSAGES, tools=TOOLS
    )
    assert not sdk.beta.messages.calls
    (req,) = sdk.messages.calls
    assert "betas" not in req and "fallbacks" not in req


def _run(turns: list[AssistantTurn]) -> tuple[list, list[str], TraceRecorder]:
    calls: list[str] = []
    gateway = build_gateway(InMemoryRepository())
    invoke = gateway.invoke

    def spy(name: str, args: dict) -> Any:
        calls.append(name)
        return invoke(name, args)

    gateway.invoke = spy  # type: ignore[method-assign]
    orch = Orchestrator(
        llm=ScriptedLLMClient(turns=turns),
        gateway=gateway,
        planner_model="claude-opus-5-6",
        fast_model="claude-sonnet-5-6",
    )
    recorder = TraceRecorder("q")
    return list(orch.run("q", recorder=recorder)), calls, recorder


@pytest.mark.parametrize(
    ("stop_reason", "notice"), [("refusal", "safety check"), ("max_tokens", "cut off")]
)
def test_declined_or_truncated_turns_run_no_tools_and_say_why(stop_reason, notice):
    turn = AssistantTurn(
        text="",
        tool_calls=[ToolCall(id="t1", name="fly_to", input={"longitude": 1, "latitude": 2})],
        assistant_content=[],
        stop_reason=stop_reason,
    )
    events, tool_calls, _ = _run([turn])
    assert tool_calls == []  # possibly incomplete or declined: never executed
    texts = [e.data["text"] for e in events if e.type == "text"]
    assert any(notice in t for t in texts)
    assert [e.type for e in events][-2:] == ["usage", "done"]


def test_cost_counts_cache_tokens_and_the_model_that_served_the_turn():
    turn = AssistantTurn(
        text="done",
        tool_calls=[],
        assistant_content=[],
        stop_reason="end_turn",
        usage=Usage(1000, 100, cache_read_input_tokens=20000, cache_creation_input_tokens=4000),
        model="claude-opus-5-5",  # a refusal fallback served it
    )
    _, _, recorder = _run([turn])
    trace = recorder.finish()
    assert trace.cache_read_tokens == 20000 and trace.cache_write_tokens == 4000
    # $4 in, $20 out, $0.20 cache read, cache writes at 1.25x input.
    expected = (1000 * 4 + 100 * 20 + 20000 * 0.20 + 4000 * 4 * 1.25) / 1e6
    assert trace.cost_usd == pytest.approx(expected)
    assert estimate_cost("claude-opus-5-5", 1000, 100, 20000, 4000) == pytest.approx(expected)
    assert estimate_cost("unknown-model", 1000, 100) == 0.0
