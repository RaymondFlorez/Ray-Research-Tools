"""OIDC token verification against a provider's published signing keys (JWKS).

Provider-agnostic: anything that serves `/.well-known/openid-configuration` and signs
tokens with an asymmetric algorithm (Keycloak, Auth0, Okta, Entra ID, Google,
Authentik, Zitadel, ...). The API never sees a client secret. The browser signs in with
Authorization Code + PKCE and sends the resulting token as a bearer token.

Security properties:
- Only asymmetric algorithms are accepted, so a token can't pick HS256 and get
  verified with a public key used as an HMAC secret (algorithm confusion).
- `iss` must equal the issuer from discovery and `aud` must include the configured
  audience. `exp` is required. Clock skew is tolerated up to `leeway_s`.
- Keys are cached. An unknown `kid` (key rotation) triggers a refetch, at most once per
  `min_refresh_interval_s`, so forged kids can't make the API hammer the provider.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from collections.abc import Callable
from typing import Any

import jwt
from jwt import PyJWK

ASYMMETRIC_ALGS = frozenset(
    {"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"}
)

Fetch = Callable[[str], dict[str, Any]]


class OidcError(ValueError):
    """The token is not valid for this API."""


class OidcUnavailable(OidcError):
    """The identity provider's discovery document or keys couldn't be fetched."""


def http_json(url: str, timeout_s: float = 5.0) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # operator-configured URL
        return json.loads(resp.read(1_000_000))


class OidcVerifier:
    def __init__(
        self,
        issuer: str,
        audience: str,
        fetch: Fetch = http_json,
        jwks_ttl_s: float = 3600,
        min_refresh_interval_s: float = 30,
        leeway_s: float = 60,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.configured_issuer = issuer.rstrip("/")
        self.audience = audience
        self._fetch = fetch
        self._jwks_ttl_s = jwks_ttl_s
        self._min_refresh_s = min_refresh_interval_s
        self._leeway_s = leeway_s
        self._clock = clock
        self._lock = threading.Lock()
        self._discovery: dict[str, Any] | None = None
        self._keys: dict[str | None, tuple[PyJWK, str | None]] = {}
        self._keys_fetched_at: float | None = None

    # --- provider metadata ---------------------------------------------------------

    def _discover(self) -> dict[str, Any]:
        if self._discovery is None:
            url = f"{self.configured_issuer}/.well-known/openid-configuration"
            try:
                doc = self._fetch(url)
            except Exception as exc:
                raise OidcUnavailable(f"OIDC discovery failed ({url}): {exc}") from exc
            issuer = str(doc.get("issuer", "")).rstrip("/")
            if issuer != self.configured_issuer:
                # Spec: the discovery issuer must match the URL it was fetched from.
                raise OidcUnavailable(
                    f"discovery issuer {doc.get('issuer')!r} != configured {self.configured_issuer!r}"
                )
            if not doc.get("jwks_uri"):
                raise OidcUnavailable("discovery document has no jwks_uri")
            self._discovery = doc
        return self._discovery

    @property
    def issuer(self) -> str:
        """`iss` exactly as the provider writes it (some keep a trailing slash)."""
        return str(self._discover()["issuer"])

    def _load_keys(self) -> None:
        jwks_uri = self._discover()["jwks_uri"]
        try:
            data = self._fetch(jwks_uri)
        except Exception as exc:
            raise OidcUnavailable(f"fetching signing keys failed ({jwks_uri}): {exc}") from exc
        keys: dict[str | None, tuple[PyJWK, str | None]] = {}
        for jwk in data.get("keys", []):
            if jwk.get("use", "sig") != "sig":
                continue  # encryption keys
            try:
                key = PyJWK(jwk)
            except Exception:  # unsupported kty/crv: skip, don't fail the whole set
                continue
            keys[jwk.get("kid")] = (key, jwk.get("alg"))
        self._keys = keys
        self._keys_fetched_at = self._clock()

    def _key_for(self, kid: str | None) -> tuple[PyJWK, str | None]:
        with self._lock:
            now = self._clock()
            stale = self._keys_fetched_at is None or now - self._keys_fetched_at > self._jwks_ttl_s
            if stale:
                self._load_keys()
            key = self._lookup(kid)
            if key is None and self._keys_fetched_at is not None:
                if now - self._keys_fetched_at >= self._min_refresh_s:
                    self._load_keys()  # the provider may have rotated keys
                    key = self._lookup(kid)
            if key is None:
                raise OidcError(f"unknown signing key {kid!r}")
            return key

    def _lookup(self, kid: str | None) -> tuple[PyJWK, str | None] | None:
        if kid is not None:
            return self._keys.get(kid)
        # No kid in the header: unambiguous only if the provider publishes one key.
        return next(iter(self._keys.values())) if len(self._keys) == 1 else None

    # --- verification ----------------------------------------------------------------

    def verify(self, token: str) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise OidcError("malformed token") from exc
        alg = header.get("alg")
        if alg not in ASYMMETRIC_ALGS:
            raise OidcError(f"unsupported alg {alg!r}")
        key, key_alg = self._key_for(header.get("kid"))
        if key_alg and key_alg != alg:
            # The provider pinned this key to one algorithm (RFC 7517 "alg").
            raise OidcError("token alg does not match its signing key")
        try:
            return jwt.decode(
                token,
                key=key.key,
                algorithms=[alg],
                audience=self.audience,
                issuer=self.issuer,
                leeway=self._leeway_s,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise OidcError("token expired") from exc
        except jwt.InvalidAudienceError as exc:
            raise OidcError("bad audience") from exc
        except jwt.InvalidIssuerError as exc:
            raise OidcError("bad issuer") from exc
        except jwt.PyJWTError as exc:
            raise OidcError(f"invalid token: {exc}") from exc

