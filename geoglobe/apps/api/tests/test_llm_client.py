"""The production LLM client's request shape and the loop's handling of stop reasons,
checked against a fake SDK client (no network, no key)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from geoglobe_api.agent.gateway import build_gateway
from geoglobe_api.agent.llm import (
    INTERRUPTED_NOTE,
    PROGRESS_UPDATES_BETA,
    REFUSAL_FALLBACK_BETA,
    AnthropicLLMClient,
    AssistantTurn,
    ScriptedLLMClient,
    ToolCall,
    Usage,
    turn_from_response,
)
from geoglobe_api.agent.orchestrator import Orchestrator
from geoglobe_api.repository import InMemoryRepository
from geoglobe_api.tracing import TraceRecorder, estimate_cost


class _Block(SimpleNamespace):
    def to_dict(self) -> dict[str, Any]:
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

    def stream(self, **kwargs: Any) -> _FakeStream:
        self.calls.append({**kwargs, "_streamed": True})
        return _FakeStream(self._response)


class _FakeStream:
    """Mimics the SDK's MessageStreamManager / MessageStream pair."""

    def __init__(self, response: SimpleNamespace) -> None:
        self._response = response
        texts = [b.text for b in response.content if b.type == "text"]
        self.text_stream = iter(word for t in texts for word in t.split(" "))

    def __enter__(self) -> _FakeStream:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def get_final_message(self) -> SimpleNamespace:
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
    assert req["thinking"] == {"type": "adaptive", "display": "updates"}
    assert req["output_config"] == {"effort": "high"}
    assert req["max_tokens"] == 16000
    assert req["betas"] == [REFUSAL_FALLBACK_BETA, PROGRESS_UPDATES_BETA]
    assert req["fallbacks"] == "default"
    # Rejected by the current models: never sent.
    for banned in ("temperature", "top_p", "top_k", "tool_choice"):
        assert banned not in req
    # The stable prefix is cached; the caller's lists are not mutated.
    assert req["tools"][-1]["cache_control"] == {"type": "ephemeral"}
    assert req["system"][-1]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in TOOLS[-1] and "cache_control" not in SYSTEM[-1]
    # ...and the conversation is cached automatically (3 of the 4 breakpoint slots).
    assert req["cache_control"] == {"type": "ephemeral"}

    # Every block (the empty thinking block included) is kept for the next turn.
    assert [b["type"] for b in turn.assistant_content] == ["thinking", "text", "tool_use"]
    assert turn.tool_calls[0].name == "fly_to"
    assert turn.usage == Usage(100, 20, cache_read_input_tokens=5000, cache_creation_input_tokens=0)
    assert turn.model == "claude-opus-5-6"


def test_fallbacks_and_progress_updates_can_be_turned_off():
    sdk = _fake_sdk(_response())
    AnthropicLLMClient(client=sdk, refusal_fallbacks=False).create(
        model="claude-sonnet-5-6", system=SYSTEM, messages=MESSAGES, tools=TOOLS
    )
    (req,) = sdk.beta.messages.calls  # progress updates still need the beta endpoint
    assert req["betas"] == [PROGRESS_UPDATES_BETA] and "fallbacks" not in req

    sdk = _fake_sdk(_response())
    AnthropicLLMClient(client=sdk, refusal_fallbacks=False, progress_updates=False).create(
        model="claude-sonnet-5-6", system=SYSTEM, messages=MESSAGES, tools=TOOLS
    )
    assert not sdk.beta.messages.calls
    (req,) = sdk.messages.calls
    assert "betas" not in req and "fallbacks" not in req
    assert req["thinking"] == {"type": "adaptive"}


def test_progress_updates_attach_to_the_tool_call_they_introduce():
    response = _response(
        content=[
            _Block(type="thinking", thinking="", signature="reasoning"),  # hidden reasoning
            _Block(type="thinking", thinking="Found the dataset; adding it.", signature="p1"),
            _Block(type="tool_use", id="a", name="add_layer", input={}),
            _Block(type="tool_use", id="b", name="fly_to", input={}),  # no note of its own
            _Block(type="thinking", thinking="Checking the result.", signature="p2"),
            _Block(type="tool_use", id="c", name="geo_query", input={}),
            _Block(type="thinking", thinking=INTERRUPTED_NOTE, signature="p3"),
        ],
        stop_reason="tool_use",
    )
    turn = AnthropicLLMClient(client=_fake_sdk(response)).create(
        model="claude-opus-5-6", system=SYSTEM, messages=MESSAGES, tools=TOOLS
    )
    assert [c.note for c in turn.tool_calls] == [
        "Found the dataset; adding it.",
        None,
        "Checking the result.",
    ]
    assert turn.text == ""  # notes are not reply text...
    assert len(turn.assistant_content) == 7  # ...and every block goes back unchanged


def test_orchestrator_emits_each_note_before_its_tool_call():
    turns = [
        AssistantTurn(
            text="",
            tool_calls=[
                ToolCall(id="t1", name="get_catalog", input={}, note="Looking at the data."),
                ToolCall(id="t2", name="get_catalog", input={}),
            ],
            assistant_content=[],
            stop_reason="tool_use",
        ),
        AssistantTurn(text="Done.", tool_calls=[], assistant_content=[]),
    ]
    orch = Orchestrator(
        llm=ScriptedLLMClient(turns),
        gateway=build_gateway(InMemoryRepository()),
        planner_model="p",
        fast_model="f",
    )
    events = [(e.type, e.data.get("text") or e.data.get("name")) for e in orch.run("q")]
    assert events[:3] == [
        ("progress", "Looking at the data."),
        ("tool_use", "get_catalog"),
        ("tool_use", "get_catalog"),
    ]


def test_streaming_reports_text_deltas_and_returns_the_full_turn():
    sdk = _fake_sdk(_response())
    deltas: list[str] = []
    turn = AnthropicLLMClient(client=sdk).create(
        model="claude-opus-5-6",
        system=SYSTEM,
        messages=MESSAGES,
        tools=TOOLS,
        on_text=deltas.append,
    )
    (req,) = sdk.beta.messages.calls
    assert req["_streamed"] and req["fallbacks"] == "default"
    assert deltas == ["Flying", "there."]
    assert turn.text == "Flying there." and turn.tool_calls[0].name == "fly_to"


def test_mid_output_fallback_drops_the_declined_partials_thinking_and_tool_calls():
    fallback = _Block(
        type="fallback",
        **{"from": {"model": "claude-opus-5-6"}},
        to={"model": "claude-opus-4-8"},
        trigger={"type": "refusal", "category": "cyber"},
    )
    response = _response(
        content=[
            _Block(type="thinking", thinking="", signature="declined"),
            _Block(type="text", text="Partial "),
            _Block(type="tool_use", id="bad", name="fly_to", input={"longitude": 0, "latitude": 0}),
            fallback,
            _Block(type="thinking", thinking="", signature="rescue"),
            _Block(type="text", text="answer."),
            _Block(type="tool_use", id="ok", name="fly_to", input={"longitude": 1, "latitude": 2}),
        ],
        model="claude-opus-4-8",
    )
    turn = AnthropicLLMClient(client=_fake_sdk(response)).create(
        model="claude-opus-5-6", system=SYSTEM, messages=MESSAGES, tools=TOOLS, on_text=print
    )
    # Before the boundary only text is kept; the fallback block stays in place.
    assert [b["type"] for b in turn.assistant_content] == [
        "text",
        "fallback",
        "thinking",
        "text",
        "tool_use",
    ]
    assert turn.assistant_content[1]["from"] == {"model": "claude-opus-5-6"}
    assert [c.id for c in turn.tool_calls] == ["ok"]
    assert turn.text == "Partial answer."
    assert turn.model == "claude-opus-4-8"


def test_real_sdk_blocks_replay_with_api_field_names():
    types = pytest.importorskip("anthropic.types.beta")
    message = types.BetaMessage.model_validate(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-4-8",
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "content": [
                {
                    "type": "fallback",
                    "from": {"model": "claude-opus-5-6"},
                    "to": {"model": "claude-opus-4-8"},
                    "trigger": {"type": "refusal", "category": "cyber"},
                },
                {"type": "text", "text": "Done.", "citations": None},
            ],
            "usage": {"input_tokens": 10, "output_tokens": 2},
        }
    )
    turn = turn_from_response(message)
    assert turn.assistant_content[0]["from"] == {"model": "claude-opus-5-6"}
    assert "from_" not in turn.assistant_content[0]
    assert turn.text == "Done."


def test_orchestrator_passes_the_delta_callback_and_honours_stop():
    import threading

    turns = [
        AssistantTurn(
            text="Looking.",
            tool_calls=[ToolCall(id="t1", name="get_catalog", input={})],
            assistant_content=[{"type": "text", "text": "Looking."}],
            stop_reason="tool_use",
        ),
        AssistantTurn(text="Never reached.", tool_calls=[], assistant_content=[]),
    ]
    llm = ScriptedLLMClient(turns)
    orch = Orchestrator(
        llm=llm,
        gateway=build_gateway(InMemoryRepository()),
        planner_model="p",
        fast_model="f",
    )
    stop = threading.Event()
    deltas: list[str] = []

    def on_delta(text: str) -> None:
        deltas.append(text)
        stop.set()  # e.g. the client disconnected while the first turn streamed

    events = list(orch.run("q", on_text_delta=on_delta, stop=stop))
    assert deltas == ["Looking."]
    assert len(llm.calls) == 1  # no second model call
    assert not [e for e in events if e.type == "tool_use"]  # no tool ran
    assert events[-1].type == "done"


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
