"""Deterministic, key-free LLM for smoke tests and offline demos (GEOGLOBE_AGENT_LLM=demo).

It ignores the query and always plays the canonical script — look up the catalog, add a
filtered earthquake layer, fly to the Pacific, summarize — so a deployed stack can be
exercised end to end (WebSocket → orchestrator → tool gateway → repository → patches)
without an Anthropic API key. It is stateless: the turn is chosen from how many
assistant turns the conversation already has, so one instance serves any number of
queries and connections.
"""

from __future__ import annotations

from typing import Any

from .llm import AssistantTurn, TextCallback, ToolCall, Usage

_TOOL_TURN = AssistantTurn(
    text="Pulling up earthquakes of magnitude 5+ around the Pacific.",
    tool_calls=[
        ToolCall(
            id="demo-1",
            name="get_catalog",
            input={},
            note="Checking which datasets are available.",
        ),
        ToolCall(
            id="demo-2",
            name="add_layer",
            input={
                "id": "demo-quakes",
                "type": "scatterplot",
                "dataset": "earthquakes",
                "filter": {"mag": {"gte": 5}},
                "color_field": "depth",
                "color_scale": "magma",
                "radius_field": "mag",
            },
        ),
        ToolCall(id="demo-3", name="fly_to", input={"longitude": 160, "latitude": 0, "zoom": 1.6}),
    ],
    assistant_content=[{"type": "text", "text": "Pulling up earthquakes."}],
    stop_reason="tool_use",
    usage=Usage(input_tokens=0, output_tokens=0),
)

_FINAL_TURN = AssistantTurn(
    text="Done — magnitude 5+ earthquakes are on the globe, centred on the Pacific. (demo LLM)",
    tool_calls=[],
    assistant_content=[{"type": "text", "text": "Done."}],
    stop_reason="end_turn",
    usage=Usage(input_tokens=0, output_tokens=0),
)


class DemoLLMClient:
    def create(
        self,
        model: str,
        system: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_text: TextCallback | None = None,
    ) -> AssistantTurn:
        # Count assistant turns since the most recent plain-text user query.
        turns_so_far = 0
        for msg in reversed(messages):
            if msg.get("role") == "user" and _is_query(msg.get("content")):
                break
            if msg.get("role") == "assistant":
                turns_so_far += 1
        turn = _TOOL_TURN if turns_so_far == 0 else _FINAL_TURN
        if on_text:
            # Stream word by word so the deployed stack exercises the delta path too.
            for i, word in enumerate(turn.text.split(" ")):
                on_text(word if i == 0 else f" {word}")
        return turn


def _is_query(content: Any) -> bool:
    """A user message that asks something (ends in text), not one carrying only tool
    results."""
    if isinstance(content, str):
        return True
    return bool(content) and isinstance(content[-1], dict) and content[-1].get("type") == "text"
