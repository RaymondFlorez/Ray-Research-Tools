"""web_fetch guardrails: redirects re-checked against the allow-list, default ports,
public addresses only (unless an outbound proxy carries the request)."""

from __future__ import annotations

import socket
import threading
import urllib.request
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from geoglobe_api.agent import action
from geoglobe_api.agent.action import (
    ActionConfig,
    ActionNotAllowed,
    check_address_public,
    check_url_allowed,
    web_fetch,
)


@pytest.fixture(scope="module")
def server() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            port = self.server.server_address[1]
            redirects = {
                "/hop": "/ok",
                "/bounce": f"http://localhost:{port}/secret",  # host not allow-listed
                "/loop": "/loop",
            }
            if self.path in redirects:
                self.send_response(302)
                self.send_header("Location", redirects[self.path])
                self.end_headers()
                return
            body = {"/ok": b"fine", "/secret": b"internal"}.get(self.path)
            self.send_response(200 if body else 404)
            self.end_headers()
            self.wfile.write(body or b"")

        def log_message(self, *args: object) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


LOCAL = ActionConfig(allowed_domains=["127.0.0.1"], testing_allow_local=True)


def test_redirects_are_followed_only_to_allowed_hosts(server):
    assert web_fetch(f"{server}/hop", LOCAL) == "fine"
    with pytest.raises(ActionNotAllowed, match="'localhost' is not on the allow-list"):
        web_fetch(f"{server}/bounce", LOCAL)


def test_redirect_loops_stop(server):
    with pytest.raises(ActionNotAllowed, match="too many redirects"):
        web_fetch(f"{server}/loop", LOCAL)


def test_only_default_ports():
    config = ActionConfig()
    assert check_url_allowed("https://example.com:443/x", config) == "example.com"
    for url in ("https://example.com:22/", "http://example.com:6379/", "https://example.com:x/"):
        with pytest.raises(ActionNotAllowed, match="port"):
            check_url_allowed(url, config)


def _resolve_to(monkeypatch, address: str) -> None:
    def fake(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    monkeypatch.setattr(action.socket, "getaddrinfo", fake)


@pytest.mark.parametrize(
    "address", ["169.254.169.254", "10.0.0.5", "127.0.0.1", "192.168.1.1", "100.64.0.1", "::1"]
)
def test_allow_listed_names_resolving_to_internal_addresses_are_refused(monkeypatch, address):
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    _resolve_to(monkeypatch, address)
    with pytest.raises(ActionNotAllowed, match="non-public"):
        check_address_public("https://data.example.com/x", ActionConfig())


def test_public_addresses_pass(monkeypatch):
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    _resolve_to(monkeypatch, "93.184.215.14")
    check_address_public("https://example.com/x", ActionConfig())


def test_proxied_requests_leave_resolution_to_the_proxy(monkeypatch):
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {"https": "http://proxy:3128"})
    monkeypatch.setattr(urllib.request, "proxy_bypass", lambda host: False)
    _resolve_to(monkeypatch, "10.0.0.5")  # would be refused if resolved locally
    check_address_public("https://example.com/x", ActionConfig())

    # A host the proxy is bypassed for (no_proxy) is connected to directly: checked.
    monkeypatch.setattr(urllib.request, "proxy_bypass", lambda host: True)
    with pytest.raises(ActionNotAllowed, match="non-public"):
        check_address_public("https://example.com/x", ActionConfig())


def test_unresolvable_hosts_are_refused(monkeypatch):
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})

    def fail(*args, **kwargs):
        raise socket.gaierror("no such host")

    monkeypatch.setattr(action.socket, "getaddrinfo", fail)
    with pytest.raises(ActionNotAllowed, match="could not resolve"):
        check_address_public("https://nowhere.example.com/", ActionConfig())


def test_allowed_domains_come_from_settings(monkeypatch):
    import json

    from geoglobe_api.config import Settings

    monkeypatch.setenv("GEOGLOBE_ACTION_ALLOWED_DOMAINS", json.dumps(["usgs.gov", "noaa.gov"]))
    assert Settings().action_allowed_domains == ["usgs.gov", "noaa.gov"]
