"""Step 12: typed production config, migrations bookkeeping, readiness, demo agent."""

import pytest

import geoglobe_api
from fastapi.testclient import TestClient
from pydantic import ValidationError

from geoglobe_api.config import Settings, get_settings
from geoglobe_api.main import create_app
from geoglobe_api.migrate import Migration, MigrationError, load_migrations, migrations_dir, pending
from geoglobe_api.repository import InMemoryRepository


def test_production_requires_database_and_strong_secret():
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings(environment="production")
    with pytest.raises(ValidationError, match="at least 32"):
        Settings(environment="production", database_url="postgresql://x", jwt_secret="short")
    ok = Settings(environment="production", database_url="postgresql://x", jwt_secret="s" * 32)
    assert ok.environment == "production"


def test_auth_required_needs_a_secret_in_any_environment():
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        Settings(auth_required=True)


def test_repo_migrations_are_found_and_ordered():
    migrations = load_migrations(migrations_dir())
    names = [m.name for m in migrations]
    assert names[:2] == ["001_init.sql", "002_rag.sql"]
    assert names == sorted(names)


def test_pending_skips_applied_and_refuses_edited_history():
    a, b = Migration("001_a.sql", "SELECT 1;"), Migration("002_b.sql", "SELECT 2;")
    assert pending([a, b], {}) == [a, b]
    assert pending([a, b], {"001_a.sql": a.checksum}) == [b]
    with pytest.raises(MigrationError, match="modified"):
        pending([a, b], {"001_a.sql": "stale-checksum"})


def test_health_and_ready():
    client = TestClient(create_app(repository=InMemoryRepository()))
    assert client.get("/health").json()["version"] == geoglobe_api.__version__
    assert client.get("/ready").json() == {"status": "ready"}


def test_demo_llm_runs_an_nl_query_end_to_end(monkeypatch):
    monkeypatch.setenv("GEOGLOBE_AGENT_LLM", "demo")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app(repository=InMemoryRepository()))
        with client.websocket_connect("/ws/agent") as ws:
            for _ in range(2):  # the demo client is stateless: a second query works too
                ws.send_json({"query": "anything"})
                types, streamed, texts = [], "", []
                while True:
                    event = ws.receive_json()
                    types.append(event["type"])
                    assert event["type"] != "error", event
                    if event["type"] == "text_delta":
                        streamed += event["data"]["text"]
                    elif event["type"] == "text":
                        # The complete text follows (and supersedes) its deltas.
                        assert streamed == event["data"]["text"]
                        texts.append(streamed)
                        streamed = ""
                    if event["type"] == "done":
                        break
                assert "patch" in types
                assert types.index("progress") < types.index("tool_use")
                assert types.index("text_delta") < types.index("text")
                assert len(texts) == 2
    finally:
        get_settings.cache_clear()


def test_blank_env_values_are_unset(monkeypatch):
    monkeypatch.setenv("GEOGLOBE_JWT_SECRET", "")
    monkeypatch.setenv("GEOGLOBE_REDIS_URL", "  ")
    s = Settings()
    assert s.jwt_secret is None and s.redis_url is None


def test_issued_token_is_accepted(monkeypatch):
    from geoglobe_api.issue_token import issue
    from geoglobe_api.security import scopes_from_claims, verify_jwt

    secret = "k" * 32
    monkeypatch.setenv("GEOGLOBE_JWT_SECRET", secret)
    get_settings.cache_clear()
    try:
        claims = verify_jwt(issue("alice", ["scene", "data"], 60), secret)
        assert claims["sub"] == "alice"
        assert scopes_from_claims(claims) == {"scene", "data"}
        with pytest.raises(SystemExit, match="unknown scopes"):
            issue("bob", ["root"], 60)
    finally:
        get_settings.cache_clear()


def test_a_running_agent_query_does_not_block_other_requests(monkeypatch):
    """The synchronous agent loop runs in a worker thread, not on the event loop."""
    import threading
    import time

    from geoglobe_api import main
    from geoglobe_api.agent.llm import AssistantTurn

    started, release = threading.Event(), threading.Event()

    class SlowLLM:
        def create(self, model, system, messages, tools, on_text=None):
            started.set()
            release.wait(timeout=10)  # a long model call
            return AssistantTurn(text="Done.", tool_calls=[], assistant_content=[])

    monkeypatch.setattr(main, "build_llm", lambda settings: SlowLLM())
    with TestClient(create_app(repository=InMemoryRepository())) as client:
        events: list[str] = []

        def run_query() -> None:
            with client.websocket_connect("/ws/agent") as ws:
                ws.send_json({"query": "slow"})
                while (event := ws.receive_json())["type"] != "done":
                    events.append(event["type"])

        worker = threading.Thread(target=run_query)
        worker.start()
        try:
            assert started.wait(timeout=5)
            t0 = time.monotonic()
            assert client.get("/health").status_code == 200
            assert time.monotonic() - t0 < 2  # answered while the model call is in flight
        finally:
            release.set()
            worker.join(timeout=10)
        assert "text" in events
