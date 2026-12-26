"""Per-user question quotas for the agent."""

from __future__ import annotations

from fastapi.testclient import TestClient

from geoglobe_api import main
from geoglobe_api.config import get_settings
from geoglobe_api.quota import InMemoryQuota, check_question_quota
from geoglobe_api.repository import InMemoryRepository


class Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def test_fixed_windows_count_per_key_and_reset():
    clock = Clock(1_000_040.0)  # 20 s into a minute: 40 s left
    quota = InMemoryQuota(clock)
    assert [quota.hit("alice", 2, 60).allowed for _ in range(3)] == [True, True, False]
    assert quota.hit("alice", 2, 60).retry_after_s == 40
    assert quota.hit("bob", 2, 60).allowed  # separate users
    clock.t += 41  # next window
    assert quota.hit("alice", 2, 60).allowed


def test_question_quota_messages_and_off_switch():
    quota = InMemoryQuota(Clock(0.0))
    assert check_question_quota(quota, "alice", 1, 0) is None
    assert "1 per minute" in check_question_quota(quota, "alice", 1, 0)
    daily = InMemoryQuota(Clock(0.0))
    assert check_question_quota(daily, "bob", 0, 1) is None
    message = check_question_quota(daily, "bob", 0, 1)
    assert "1 per day" in message and "min" in message
    assert all(check_question_quota(quota, "carol", 0, 0) is None for _ in range(50))


def test_socket_refuses_questions_over_the_limit_and_stays_open(monkeypatch):
    monkeypatch.setenv("GEOGLOBE_AGENT_LLM", "demo")
    monkeypatch.setenv("GEOGLOBE_AGENT_QUESTIONS_PER_MINUTE", "2")
    get_settings.cache_clear()
    try:
        client = TestClient(main.create_app(repository=InMemoryRepository()))
        with client.websocket_connect("/ws/agent") as ws:
            for _ in range(2):
                ws.send_json({"query": "go"})
                while (event := ws.receive_json())["type"] != "done":
                    assert event["type"] != "error", event
            ws.send_json({"query": "one too many"})
            event = ws.receive_json()
            assert event["type"] == "error" and event["data"]["status"] == 429
            assert "2 per minute" in event["data"]["message"]
            ws.send_json({"type": "reset"})  # the socket is still usable
            assert ws.receive_json()["type"] == "reset"
    finally:
        get_settings.cache_clear()
