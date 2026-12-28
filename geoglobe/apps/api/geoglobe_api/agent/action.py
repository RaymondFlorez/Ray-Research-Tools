"""ACTION tools ("openClaw" category): web_fetch + geocode, with guardrails.

These reach outside the system, so they're the most sensitive tools: web_fetch is
constrained by a domain allow-list (checked again on every redirect), default ports,
public addresses only, and a response size cap; geocode resolves against a small
built-in gazetteer offline (production would call a geocoding API behind the same
allow-list). ARCHITECTURE §6.2 / §6.4.
"""

from __future__ import annotations

import ipaddress
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urlparse

# A tiny offline gazetteer so geocode works without a network API. Production swaps in a
# real geocoder (allow-listed) — the tool contract is unchanged.
GAZETTEER: dict[str, tuple[float, float]] = {
    "tokyo": (139.69, 35.69),
    "san francisco": (-122.42, 37.77),
    "los angeles": (-118.24, 34.05),
    "kathmandu": (85.32, 27.71),
    "reykjavik": (-21.94, 64.15),
    "santiago": (-70.65, -33.45),
    "jakarta": (106.85, -6.21),
    "anchorage": (-149.9, 61.22),
    "the pacific": (160.0, 0.0),
    "pacific ocean": (160.0, 0.0),
}


class ActionNotAllowed(ValueError):
    """Raised when an action tool call violates a guardrail (domain, size)."""


DEFAULT_ALLOWED_DOMAINS = ["example.com", "wikipedia.org", "usgs.gov"]
MAX_REDIRECTS = 5


@dataclass
class ActionConfig:
    allowed_domains: list[str] = field(default_factory=lambda: list(DEFAULT_ALLOWED_DOMAINS))
    max_bytes: int = 200_000
    # Tests only: let web_fetch reach a server on this machine (any port, any address).
    testing_allow_local: bool = False


def check_url_allowed(url: str, config: ActionConfig) -> str:
    """Validate a URL against the allow-list. Returns the normalized host or raises."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ActionNotAllowed(f"scheme '{parsed.scheme}' not allowed")
    host = parsed.hostname or ""
    if not any(host == d or host.endswith("." + d) for d in config.allowed_domains):
        raise ActionNotAllowed(f"domain '{host}' is not on the allow-list")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ActionNotAllowed("invalid port") from exc
    if port is not None and port != {"http": 80, "https": 443}[parsed.scheme]:
        if not config.testing_allow_local:
            raise ActionNotAllowed(f"port {port} not allowed")
    return host


def check_address_public(url: str, config: ActionConfig) -> None:
    """Refuse a host that resolves to a private, loopback, link-local or otherwise
    non-public address (e.g. cloud metadata at 169.254.169.254), so an allow-listed
    name can't be pointed at internal services.

    Skipped when the request goes through an outbound proxy: the proxy resolves the
    name and enforces egress. Proxy exceptions (no_proxy) usually include exactly the
    internal ranges, so a bypassed host is always checked."""
    if config.testing_allow_local:
        return
    parsed = urlparse(url)
    host = parsed.hostname or ""
    if parsed.scheme in urllib.request.getproxies() and not urllib.request.proxy_bypass(host):
        return
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise ActionNotAllowed(f"could not resolve '{host}'") from exc
    for info in infos:
        address = ipaddress.ip_address(info[4][0].split("%")[0])
        if not address.is_global:
            raise ActionNotAllowed(f"'{host}' resolves to a non-public address")


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to a URL that passes the same checks as the first one."""

    max_redirections = MAX_REDIRECTS

    def __init__(self, config: ActionConfig) -> None:
        self._config = config

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        check_url_allowed(newurl, self._config)
        check_address_public(newurl, self._config)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def geocode(place: str) -> tuple[float, float]:
    """Resolve a place name to (longitude, latitude) via the gazetteer."""
    key = place.strip().lower()
    if key in GAZETTEER:
        return GAZETTEER[key]
    raise ActionNotAllowed(f"unknown place '{place}' (offline gazetteer)")


def web_fetch(url: str, config: ActionConfig) -> str:
    """Fetch an allow-listed URL, capped at config.max_bytes. Every redirect hop is
    checked like the first URL."""
    check_url_allowed(url, config)
    check_address_public(url, config)
    opener = urllib.request.build_opener(_CheckedRedirects(config))
    try:
        with opener.open(url, timeout=10) as resp:  # noqa: S310 (checked above)
            data = resp.read(config.max_bytes + 1)
    except urllib.error.HTTPError as exc:
        if exc.code in (301, 302, 303, 307, 308):
            raise ActionNotAllowed(f"too many redirects (limit {MAX_REDIRECTS})") from exc
        raise ActionNotAllowed(f"HTTP {exc.code} from {urlparse(url).hostname}") from exc
    if len(data) > config.max_bytes:
        data = data[: config.max_bytes]
    return data.decode("utf-8", errors="replace")


ACTION_TOOLS = [
    {
        "name": "geocode",
        "description": "Resolve a place name to [longitude, latitude] so you can fly_to it "
        "or filter data around it.",
        "input_schema": {
            "type": "object",
            "properties": {"place": {"type": "string"}},
            "required": ["place"],
            "additionalProperties": False,
        },
    },
    {
        "name": "web_fetch",
        "description": "Fetch the text of an allow-listed URL (size-capped). Use for live "
        "context you then visualize on the globe.",
        "input_schema": {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
            "additionalProperties": False,
        },
    },
]
ACTION_TOOL_NAMES = {t["name"] for t in ACTION_TOOLS}
