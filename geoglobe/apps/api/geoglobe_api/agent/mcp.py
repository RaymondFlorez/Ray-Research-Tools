"""MCP client: connect to external MCP servers, discover their tools, and expose them
through the unified Tool Gateway with a namespace prefix (ARCHITECTURE §6.3).

`MCPConnection` is the boundary. `StaticMCPConnection` is a dependency-free test double;
`HttpMCPConnection` talks to a real server over Streamable HTTP with the `mcp` SDK
(`agent` extra, imported lazily).

MCP servers are external: their tool descriptions go into the model's prompt and their
results into its context, so only configure servers you trust as much as the agent's
other tools. Access is scoped per server (`mcp:<server>`, or `mcp` for all).
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar

log = logging.getLogger(__name__)
T = TypeVar("T")


class MCPConnection(Protocol):
    """A live connection to one MCP server."""

    name: str

    def list_tools(self) -> list[dict[str, Any]]: ...
    def call_tool(self, tool: str, args: dict[str, Any]) -> str: ...


@dataclass
class StaticMCPConnection:
    """Test/dev double: a fixed tool list and handlers, no transport."""

    name: str
    tools: list[dict[str, Any]]
    handlers: dict[str, Any]  # tool name -> callable(args) -> str

    def list_tools(self) -> list[dict[str, Any]]:
        return self.tools

    def call_tool(self, tool: str, args: dict[str, Any]) -> str:
        handler = self.handlers.get(tool)
        if handler is None:
            raise KeyError(f"MCP server '{self.name}' has no tool '{tool}'")
        return handler(args)


NAMESPACE_SEP = "__"


def namespaced(server: str, tool: str) -> str:
    return f"{server}{NAMESPACE_SEP}{tool}"


def split_namespaced(name: str) -> tuple[str, str] | None:
    if NAMESPACE_SEP not in name:
        return None
    server, tool = name.split(NAMESPACE_SEP, 1)
    return server, tool


# Tool names the Messages API accepts; a namespaced name that doesn't fit is skipped.
_TOOL_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
MAX_RESULT_CHARS = 20_000


class MCPToolError(Exception):
    """The server ran the tool and reported an error (`isError`)."""


@dataclass
class HttpMCPConnection:
    """A Streamable HTTP MCP server, used synchronously from the agent's worker thread.

    Each operation opens a short-lived client session (no connection is held between
    calls, so a server restart or a dropped socket costs nothing). The tool list is
    cached for `tools_ttl_s`; a failed listing is retried after `retry_after_s`, so an
    unreachable server neither blocks every new chat nor stays hidden for long.
    """

    name: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    timeout_s: float = 30.0
    tools_ttl_s: float = 300.0
    retry_after_s: float = 30.0
    _tools: list[dict[str, Any]] | None = field(default=None, init=False, repr=False)
    _tools_at: float = field(default=0.0, init=False, repr=False)
    _failed_at: float | None = field(default=None, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def list_tools(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        with self._lock:
            if self._tools is not None and now - self._tools_at < self.tools_ttl_s:
                return self._tools
            if self._failed_at is not None and now - self._failed_at < self.retry_after_s:
                return self._tools or []
        try:
            tools = self._run(_list_all_tools)
        except Exception as exc:
            log.warning("MCP server %r unavailable: %s", self.name, exc)
            with self._lock:
                self._failed_at = time.monotonic()
                return self._tools or []  # keep serving a stale list rather than none
        with self._lock:
            self._tools, self._tools_at, self._failed_at = tools, time.monotonic(), None
        return tools

    def call_tool(self, tool: str, args: dict[str, Any]) -> str:
        async def call(client: Any) -> tuple[bool, str]:
            result = await client.call_tool(tool, args)
            return bool(getattr(result, "is_error", False)), _result_text(result)

        is_error, text = self._run(call)
        if is_error:
            raise MCPToolError(text or "tool reported an error")
        return text

    def _run(self, fn: Callable[[Any], Awaitable[T]]) -> T:
        import anyio  # dependency of the mcp SDK

        async def go() -> T:
            from mcp import Client

            if not self.headers:
                async with Client(self.url, read_timeout_seconds=self.timeout_s) as client:
                    return await fn(client)
            import httpx2
            from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

            async with create_mcp_http_client(
                headers=self.headers, timeout=httpx2.Timeout(self.timeout_s)
            ) as http:
                transport = streamable_http_client(self.url, http_client=http)
                async with Client(transport, read_timeout_seconds=self.timeout_s) as client:
                    return await fn(client)

        # The agent loop runs in a worker thread with no event loop of its own. Run in an
        # empty context: asyncio.to_thread copies the caller's context variables, and
        # the async-library marker among them makes anyio think a loop is running here.
        try:
            return contextvars.Context().run(anyio.run, go)
        except BaseExceptionGroup as group:
            # The SDK's task groups wrap failures; report the underlying error.
            raise _first_leaf(group) from group


def _first_leaf(group: BaseExceptionGroup) -> BaseException:
    exc: BaseException = group
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return exc


async def _list_all_tools(client: Any) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        page = await client.list_tools(cursor=cursor)
        for t in page.tools:
            tools.append(
                {
                    "name": t.name,
                    "description": t.description or t.title or f"{t.name} (MCP tool)",
                    "input_schema": t.input_schema or {"type": "object"},
                }
            )
        cursor = page.next_cursor
        if not cursor:
            return tools


def _result_text(result: Any) -> str:
    """Flatten a CallToolResult for the model: text blocks joined; structured content as
    JSON when there is no text; other block types noted by type. Capped in size."""
    parts: list[str] = []
    for block in getattr(result, "content", None) or []:
        if getattr(block, "type", None) == "text":
            parts.append(block.text)
        else:
            parts.append(f"[{getattr(block, 'type', 'content')} omitted]")
    text = "\n".join(parts)
    structured = getattr(result, "structured_content", None)
    if not text and structured is not None:
        text = json.dumps(structured, default=str)
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + f"\n[truncated at {MAX_RESULT_CHARS} characters]"
    return text


def valid_tool_name(name: str) -> bool:
    return bool(_TOOL_NAME.match(name))
