"""The production MCP connection against a real MCP server over Streamable HTTP, and
per-server MCP scopes."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator

import pytest

pytest.importorskip("mcp")
uvicorn = pytest.importorskip("uvicorn")

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

from geoglobe_api.agent.gateway import build_gateway  # noqa: E402
from geoglobe_api.agent.mcp import HttpMCPConnection  # noqa: E402
from geoglobe_api.config import Settings  # noqa: E402
from geoglobe_api.repository import InMemoryRepository  # noqa: E402
from geoglobe_api.security import oidc_scopes  # noqa: E402

TOKEN = "Bearer test-token"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server_url() -> Iterator[str]:
    mcp = MCPServer("calc")

    @mcp.tool()
    def add(a: int, b: int) -> str:
        """Add two integers."""
        return str(a + b)

    @mcp.tool()
    def boom() -> str:
        """Always fails."""
        raise ToolError("kaboom")

    inner = mcp.streamable_http_app()

    async def app(scope, receive, send):  # require the configured header
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            if headers.get(b"authorization", b"").decode() != TOKEN:
                await send({"type": "http.response.start", "status": 401, "headers": []})
                await send({"type": "http.response.body", "body": b"unauthorized"})
                return
        await inner(scope, receive, send)

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "MCP test server did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/mcp"
    server.should_exit = True
    thread.join(timeout=5)


def _conn(url: str, **kw) -> HttpMCPConnection:
    return HttpMCPConnection(name="calc", url=url, headers={"Authorization": TOKEN}, **kw)


def test_lists_and_calls_tools_over_http(server_url):
    conn = _conn(server_url)
    tools = {t["name"]: t for t in conn.list_tools()}
    assert set(tools) == {"add", "boom"}
    assert tools["add"]["description"] == "Add two integers."
    assert set(tools["add"]["input_schema"]["properties"]) == {"a", "b"}
    assert conn.call_tool("add", {"a": 2, "b": 3}) == "5"


def test_tool_errors_and_auth_failures_surface_to_the_model(server_url):
    gateway = build_gateway(InMemoryRepository(), mcp_connections=[_conn(server_url)])
    ok = gateway.invoke("calc__add", {"a": 1, "b": 1}).outcome
    assert (ok.result, ok.is_error) == ("2", False)
    failed = gateway.invoke("calc__boom", {}).outcome
    assert failed.is_error and "kaboom" in failed.result

    # Wrong credentials: the server is skipped (no tools), not a crash.
    no_auth = HttpMCPConnection(name="calc", url=server_url, timeout_s=5)
    assert no_auth.list_tools() == []


def test_unreachable_server_is_skipped_and_not_retried_immediately():
    conn = HttpMCPConnection(name="down", url=f"http://127.0.0.1:{_free_port()}/mcp", timeout_s=2)
    t0 = time.monotonic()
    assert conn.list_tools() == []
    assert conn.list_tools() == []  # within retry_after_s: no second attempt
    assert time.monotonic() - t0 < 10


def test_tool_list_is_cached(server_url):
    conn = _conn(server_url)
    first = conn.list_tools()
    conn.url = "http://127.0.0.1:1/unused"  # a refetch would fail
    assert conn.list_tools() is first


def test_per_server_scopes(server_url):
    conn = _conn(server_url)

    def names(scopes):
        gw = build_gateway(InMemoryRepository(), mcp_connections=[conn], granted_scopes=scopes)
        return {d["name"] for d in gw.definitions()}, gw

    hidden, gw = names({"scene", "data"})
    assert "calc__add" not in hidden  # not offered to the model...
    refused = gw.invoke("calc__add", {"a": 1, "b": 2}).outcome
    assert refused.is_error and "mcp:calc" in refused.result  # ...and refused by name

    for scopes in ({"mcp:calc"}, {"mcp"}):
        offered, gw = names(scopes)
        assert "calc__add" in offered
        assert gw.invoke("calc__add", {"a": 1, "b": 2}).outcome.result == "3"

    other, _ = names({"mcp:weather"})
    assert "calc__add" not in other


def test_token_claims_can_grant_a_single_mcp_server():
    claims = {"scope": "openid geoglobe:mcp:calc mcp:Bad_Name mcp:"}
    assert oidc_scopes(claims, "scene") == {"scene", "mcp:calc"}


def test_mcp_servers_setting_parses_json(monkeypatch):
    servers = [{"name": "calc", "url": "https://mcp.example/mcp", "headers": {"X-Key": "k"}}]
    monkeypatch.setenv("GEOGLOBE_MCP_SERVERS", json.dumps(servers))
    (calc,) = Settings().mcp_servers
    assert (calc.name, calc.headers, calc.timeout_s) == ("calc", {"X-Key": "k"}, 30.0)

    for bad in (
        [{"name": "Bad Name", "url": "https://x"}],
        [{"name": "a_b", "url": "https://x"}],  # "_" would blur the "__" separator
        [{"name": "calc", "url": "ftp://x"}],
        [{"name": "calc", "url": "https://x"}, {"name": "calc", "url": "https://y"}],
    ):
        monkeypatch.setenv("GEOGLOBE_MCP_SERVERS", json.dumps(bad))
        with pytest.raises(ValueError):
            Settings()


def test_agent_socket_offers_and_runs_mcp_tools(server_url, monkeypatch):
    from fastapi.testclient import TestClient

    from geoglobe_api import main
    from geoglobe_api.agent.llm import AssistantTurn, ToolCall

    seen: dict = {}

    class CallsAdd:
        def create(self, model, system, messages, tools, on_text=None):
            if "tools" not in seen:
                seen["tools"] = {t["name"] for t in tools}
                return AssistantTurn(
                    text="",
                    tool_calls=[ToolCall(id="c1", name="calc__add", input={"a": 4, "b": 5})],
                    assistant_content=[],
                    stop_reason="tool_use",
                )
            seen["result"] = messages[-1]["content"][0]
            return AssistantTurn(text="9", tool_calls=[], assistant_content=[])

    monkeypatch.setattr(main, "build_llm", lambda settings: CallsAdd())
    monkeypatch.setattr(main, "_mcp_connections", [_conn(server_url)])
    client = TestClient(main.create_app(repository=InMemoryRepository()))
    with client.websocket_connect("/ws/agent") as ws:
        ws.send_json({"query": "add 4 and 5"})
        while ws.receive_json()["type"] != "done":
            pass
    assert {"calc__add", "calc__boom"} <= seen["tools"]
    assert seen["result"]["content"] == "9" and not seen["result"]["is_error"]
