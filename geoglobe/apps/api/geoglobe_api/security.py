"""Authentication + authorization (ARCHITECTURE §8, Step 10).

Bearer-token auth with scope extraction. Two token kinds, chosen by the token's `alg`:

- HS256 operator tokens, signed with GEOGLOBE_JWT_SECRET (`python -m
  geoglobe_api.issue_token`): service accounts, smoke tests, break-glass access.
- OIDC tokens from a real identity provider (GEOGLOBE_OIDC_ISSUER), verified against
  the provider's JWKS (see oidc.py). Every signed-in user gets
  GEOGLOBE_OIDC_DEFAULT_SCOPES; more app scopes come from the token's claims.

Both produce the same `AuthContext`. Scopes flow into the Tool Gateway, which enforces
them per tool.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, WebSocket

from .config import Settings, get_settings
from .oidc import OidcError, OidcUnavailable, OidcVerifier

ALL_SCOPES = {"scene", "data", "rag", "action", "mcp", "traces"}
# `traces` is for operators: it reads every user's agent traces (questions included).
# `mcp` grants every configured MCP server; `mcp:<server>` grants just that one.
_MCP_SERVER_SCOPE = re.compile(r"^mcp:[a-z0-9][a-z0-9_-]{0,31}$")


def is_app_scope(name: str) -> bool:
    return name in ALL_SCOPES or bool(_MCP_SERVER_SCOPE.match(name))

WS_AUTH_TIMEOUT_S = 10.0


@dataclass
class AuthContext:
    subject: str
    scopes: set[str]
    # The token's `exp` (Unix time). A long-lived connection such as the agent socket
    # must stop honouring the token after this. None: no expiry (auth disabled).
    expires_at: float | None = None

    def expired(self, now: float | None = None) -> bool:
        return self.expires_at is not None and (now or time.time()) >= self.expires_at


class JwtError(ValueError):
    pass


class AuthUnavailable(JwtError):
    """Can't verify right now (identity provider unreachable): 503, not 401."""


def _b64url_decode(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def sign_jwt(claims: dict, secret: str) -> str:
    """Mint an HS256 JWT (used by tests and dev tooling)."""
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload = _b64url_encode(json.dumps(claims).encode())
    signing_input = f"{header}.{payload}".encode()
    sig = _b64url_encode(hmac.new(secret.encode(), signing_input, hashlib.sha256).digest())
    return f"{header}.{payload}.{sig}"


def verify_jwt(token: str, secret: str, audience: str | None = None) -> dict:
    """Verify an HS256 JWT and return its claims, or raise JwtError."""
    try:
        header_b64, payload_b64, sig_b64 = token.split(".")
    except ValueError as exc:
        raise JwtError("malformed token") from exc

    header = json.loads(_b64url_decode(header_b64))
    if header.get("alg") != "HS256":
        raise JwtError(f"unsupported alg {header.get('alg')}")

    signing_input = f"{header_b64}.{payload_b64}".encode()
    expected = hmac.new(secret.encode(), signing_input, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, _b64url_decode(sig_b64)):
        raise JwtError("bad signature")

    claims = json.loads(_b64url_decode(payload_b64))
    if "exp" in claims and time.time() > float(claims["exp"]):
        raise JwtError("token expired")
    if audience and claims.get("aud") != audience:
        raise JwtError("bad audience")
    return claims


def scopes_from_claims(claims: dict) -> set[str]:
    raw = claims.get("scope") or claims.get("scopes") or ""
    if isinstance(raw, str):
        return {s for s in raw.split() if s}
    if isinstance(raw, list):
        return {str(s) for s in raw}
    return set()


def _claim_values(claims: dict) -> set[str]:
    """Every string a provider might use to grant app permissions: OAuth scopes
    (`scope`, Entra's `scp`), and roles/groups (`roles`, `groups`, Keycloak's
    `realm_access.roles`)."""
    values = set(scopes_from_claims(claims))
    scp = claims.get("scp")
    if isinstance(scp, str):
        values |= set(scp.split())
    for key in ("roles", "groups"):
        if isinstance(claims.get(key), list):
            values |= {str(v) for v in claims[key]}
    realm = claims.get("realm_access")
    if isinstance(realm, dict) and isinstance(realm.get("roles"), list):
        values |= {str(v) for v in realm["roles"]}
    return values


def oidc_scopes(claims: dict, default_scopes: str) -> set[str]:
    """App scopes for an OIDC user: the defaults, plus any app scope the token grants by
    name, either bare (`action`) or namespaced (`geoglobe:action`), which is safer in a
    shared identity provider where a role called "data" may mean something else."""
    granted = set(default_scopes.split())
    for value in _claim_values(claims):
        name = value.removeprefix("geoglobe:")
        if is_app_scope(name):
            granted.add(name)
    return {s for s in granted if is_app_scope(s)}


_verifiers: dict[tuple[str, str], OidcVerifier] = {}


def get_oidc_verifier(settings: Settings) -> OidcVerifier:
    """One verifier (and JWKS cache) per issuer/audience for the process."""
    assert settings.oidc_issuer and settings.oidc_audience  # enforced by Settings
    key = (settings.oidc_issuer, settings.oidc_audience)
    if key not in _verifiers:
        _verifiers[key] = OidcVerifier(settings.oidc_issuer, settings.oidc_audience)
    return _verifiers[key]


def _peek_alg(token: str) -> str | None:
    try:
        header = json.loads(_b64url_decode(token.split(".")[0]))
    except (ValueError, IndexError) as exc:
        raise JwtError("malformed token") from exc
    return header.get("alg") if isinstance(header, dict) else None


def _context_from_token(token: str, settings: Settings) -> AuthContext:
    if _peek_alg(token) == "HS256":
        if not settings.jwt_secret:
            raise JwtError("operator tokens are not enabled (no GEOGLOBE_JWT_SECRET)")
        claims = verify_jwt(token, settings.jwt_secret, settings.jwt_audience)
        return AuthContext(
            subject=str(claims.get("sub", "unknown")),
            scopes=scopes_from_claims(claims),
            expires_at=_exp(claims),
        )
    if not settings.oidc_issuer:
        raise JwtError("unsupported token: OIDC sign-in is not configured")
    try:
        claims = get_oidc_verifier(settings).verify(token)
    except OidcUnavailable as exc:
        raise AuthUnavailable(str(exc)) from exc
    except OidcError as exc:
        raise JwtError(str(exc)) from exc
    return AuthContext(
        subject=str(claims["sub"]),
        scopes=oidc_scopes(claims, settings.oidc_default_scopes),
        expires_at=_exp(claims),
    )


def _exp(claims: dict) -> float | None:
    exp = claims.get("exp")
    return float(exp) if isinstance(exp, int | float) else None


def require_auth(
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> AuthContext:
    """FastAPI dependency. When auth is disabled (dev), grants all scopes; otherwise
    requires a valid bearer token and returns its scopes."""
    if not settings.auth_required:
        return AuthContext(subject="anonymous", scopes=set(ALL_SCOPES))
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    try:
        return _context_from_token(authorization[7:], settings)
    except AuthUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except JwtError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


def require_scope(scope: str):
    """FastAPI dependency factory: a signed-in caller holding `scope` (403 otherwise).
    With auth disabled (dev) everyone holds every scope."""

    def dependency(auth: AuthContext = Depends(require_auth)) -> AuthContext:
        if scope not in auth.scopes:
            raise HTTPException(status_code=403, detail=f"missing scope: {scope}")
        return auth

    return dependency


async def authenticate_ws(ws: WebSocket, settings: Settings) -> AuthContext:
    """Authenticate an accepted WebSocket. Browsers can't set headers on a WebSocket
    handshake, so the client's first message carries the token:
    `{"type": "auth", "token": "<jwt>"}`. Keeping it out of the URL keeps it out of
    proxy and server access logs. A `?token=` query parameter is still accepted from
    older clients. Raises JwtError so the caller can report it and close with 1008."""
    if not settings.auth_required:
        return AuthContext(subject="anonymous", scopes=set(ALL_SCOPES))
    token = ws.query_params.get("token")
    if not token:
        try:
            first = await asyncio.wait_for(ws.receive_json(), timeout=WS_AUTH_TIMEOUT_S)
        except TimeoutError as exc:
            raise JwtError("no auth message received") from exc
        except ValueError as exc:  # not JSON
            raise JwtError("first message must be {type: auth, token}") from exc
        if not isinstance(first, dict) or first.get("type") != "auth":
            raise JwtError("first message must be {type: auth, token}")
        token = first.get("token")
    if not token or not isinstance(token, str):
        raise JwtError("missing token")
    return _context_from_token(token, settings)
