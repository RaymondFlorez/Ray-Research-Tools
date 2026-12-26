"""Conversations: follow-ups see earlier queries, queries carry the client's scene, and
the history stays valid (every tool_use answered, roles alternating) whatever happens."""

from __future__ import annotations

import json

import pytest

from fastapi.testclient import TestClient

from geoglobe_api import main
from geoglobe_api.agent.gateway import build_gateway
from geoglobe_api.agent.llm import AssistantTurn, ScriptedLLMClient, ToolCall, Usage
from geoglobe_api.agent.orchestrator import Orchestrator, scene_summary
from geoglobe_api.repository import InMemoryRepository

SCENE = {
    "viewport": {"longitude": 139.6917, "latitude": 35.6895, "zoom": 4.123456},
    "time": {"current": None, "range": None},
    "layers": [
        {
            "id": "quakes",
            "type": "scatterplot",
            "source": {"kind": "geo-query", "dataset": "earthquakes"},
            "encoding": {"color": {"field": "depth", "scale": "magma"}, "fill": [1, 2, 3, 4]},
            "visible": True,
            "opacity": 1,
        }
    ],
    "selection": {"layerId": "quakes", "featureIds": [str(i) for i in range(50)]},
    "annotations": [{"id": "a1", "longitude": 0, "latitude": 0, "text": "x" * 500}],
}


def _text(text: str) -> AssistantTurn:
    return AssistantTurn(text=text, tool_calls=[], assistant_content=[{"type": "text", "text": text}])


def _orch(turns: list[AssistantTurn], **kw) -> tuple[Orchestrator, ScriptedLLMClient]:
    llm = ScriptedLLMClient(turns)
    gateway = build_gateway(InMemoryRepository())
    return Orchestrator(llm=llm, gateway=gateway, planner_model="p", fast_model="f", **kw), llm


def _check_valid(messages: list[dict]) -> None:
    """Roles alternate and every tool_use has a tool_result in the next message."""
    roles = [m["role"] for m in messages]
    assert all(a != b for a, b in zip(roles, roles[1:], strict=False)), roles
    for i, m in enumerate(messages):
        if m["role"] != "assistant":
            continue
        used = {b["id"] for b in m["content"] if b.get("type") == "tool_use"}
        if used:
            answered = {
                b["tool_use_id"] for b in messages[i + 1]["content"] if b.get("type") == "tool_result"
            }
            assert used <= answered


def test_follow_ups_see_earlier_queries_and_the_scene():
    orch, llm = _orch([_text("Added."), _text("Removed.")])
    list(orch.run("show earthquakes", scene=SCENE))
    list(orch.run("now remove that layer", scene=SCENE))

    second = llm.calls[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    assert second[0]["content"][-1]["text"] == "show earthquakes"
    scene_block, query = second[2]["content"]
    assert scene_block["text"].startswith("<scene>") and '"id":"quakes"' in scene_block["text"]
    assert query["text"] == "now remove that layer"
    assert llm.calls[1]["model"] == "p"  # each query starts on the planner


def test_scene_summary_is_compact_and_capped():
    summary = json.loads(scene_summary(SCENE))
    assert summary["camera"] == {"longitude": 139.692, "latitude": 35.69, "zoom": 4.123}
    assert summary["layers"][0]["color"] == {"field": "depth", "scale": "magma"}
    assert "encoding" not in summary["layers"][0]  # no fill arrays etc.
    assert summary["selection"]["count"] == 50 and len(summary["selection"]["featureIds"]) == 20
    assert len(summary["annotations"][0]["text"]) == 80

    huge = {**SCENE, "layers": [{**SCENE["layers"][0], "id": f"layer-{i}" * 20} for i in range(200)]}
    assert len(scene_summary(huge)) <= 6000
    assert scene_summary({"viewport": "nonsense", "layers": [1, None]})  # tolerant of junk


def test_stopped_turns_leave_a_valid_history():
    calls = [ToolCall(id="t1", name="get_catalog", input={})]
    truncated = AssistantTurn(
        text="Let me", tool_calls=calls, assistant_content=[], stop_reason="max_tokens"
    )
    orch, llm = _orch([truncated, _text("ok")])
    list(orch.run("first"))
    list(orch.run("second"))
    _check_valid(llm.calls[1]["messages"])
    assert orch.messages[1]["content"] == [] and "Not run" in orch.messages[2]["content"][0]["content"]


def test_a_run_ended_by_the_turn_cap_merges_the_next_query():
    loop = AssistantTurn(
        text="",
        tool_calls=[ToolCall(id="t1", name="get_catalog", input={})],
        assistant_content=[{"type": "tool_use", "id": "t1", "name": "get_catalog", "input": {}}],
        stop_reason="tool_use",
    )
    orch, llm = _orch([loop, _text("done")], max_turns=1)
    list(orch.run("first"))
    list(orch.run("second"))
    msgs = llm.calls[1]["messages"]
    _check_valid(msgs)
    assert [b["type"] for b in msgs[-1]["content"]] == ["tool_result", "text"]


def test_long_conversations_start_over_with_a_notice():
    big = AssistantTurn(
        text="a", tool_calls=[], assistant_content=[], usage=Usage(input_tokens=10, cache_read_input_tokens=300)
    )
    orch, llm = _orch([big, _text("b")], max_context_tokens=100)
    list(orch.run("first"))
    events = list(orch.run("second"))
    assert events[0].type == "notice"
    assert len(llm.calls[1]["messages"]) == 1


def test_socket_keeps_the_conversation_until_reset(monkeypatch):
    llm = ScriptedLLMClient([_text("one"), _text("two"), _text("three")])
    monkeypatch.setattr(main, "build_llm", lambda settings: llm)
    client = TestClient(main.create_app(repository=InMemoryRepository()))

    def ask(ws, payload):
        ws.send_json(payload)
        while ws.receive_json()["type"] != "done":
            pass

    with client.websocket_connect("/ws/agent") as ws:
        ask(ws, {"query": "q1", "scene": SCENE})
        ask(ws, {"query": "q2", "scene": "not a scene"})  # ignored, not an error
        ws.send_json({"type": "reset"})
        assert ws.receive_json()["type"] == "reset"
        ask(ws, {"query": "q3"})
    assert len(llm.calls[1]["messages"]) == 3  # q1, one, q2
    # After the reset, q3 starts a fresh conversation.
    assert llm.calls[2]["messages"] == [{"role": "user", "content": [{"type": "text", "text": "q3"}]}]


def test_tool_rate_limits_reset_for_each_question():
    geocodes = [ToolCall(id=f"g{i}", name="geocode", input={"place": "tokyo"}) for i in range(20)]
    calls_all = AssistantTurn(
        text="",
        tool_calls=geocodes,
        assistant_content=[
            {"type": "tool_use", "id": c.id, "name": c.name, "input": c.input} for c in geocodes
        ],
        stop_reason="tool_use",
    )
    orch, llm = _orch([calls_all, _text("done"), calls_all, _text("done again")])
    list(orch.run("geocode tokyo twenty times"))
    list(orch.run("and again"))  # 21st-40th geocode of the conversation, 1st-20th of this question
    results = [b for b in llm.calls[3]["messages"][-1]["content"] if b.get("type") == "tool_result"]
    assert len(results) == 20 and not any(r["is_error"] for r in results)


def test_socket_stops_answering_once_the_token_expires(monkeypatch):
    import time

    from starlette.websockets import WebSocketDisconnect

    from geoglobe_api import security
    from geoglobe_api.config import get_settings

    secret = "s" * 32
    monkeypatch.setenv("GEOGLOBE_AUTH_REQUIRED", "true")
    monkeypatch.setenv("GEOGLOBE_JWT_SECRET", secret)
    monkeypatch.setenv("GEOGLOBE_AGENT_LLM", "demo")
    get_settings.cache_clear()
    try:
        now = time.time()
        token = security.sign_jwt({"sub": "alice", "scope": "scene data", "exp": now + 60}, secret)
        client = TestClient(main.create_app(repository=InMemoryRepository()))
        with client.websocket_connect("/ws/agent") as ws:
            ws.send_json({"type": "auth", "token": token})
            assert ws.receive_json()["type"] == "ready"
            ws.send_json({"query": "first"})
            while (event := ws.receive_json())["type"] != "done":
                assert event["type"] != "error", event

            monkeypatch.setattr(security.time, "time", lambda: now + 120)
            ws.send_json({"query": "second"})
            event = ws.receive_json()
            assert event["type"] == "error" and event["data"]["status"] == 401
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 1008
    finally:
        get_settings.cache_clear()
