"""OIDC sign-in: JWKS verification, scope mapping, and the full Authorization Code +
PKCE flow against a real (fake) provider over HTTP."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import urllib.parse
import urllib.request
from collections.abc import Iterator

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from jwt.algorithms import ECAlgorithm
from pydantic import ValidationError

from geoglobe_api import security
from geoglobe_api.config import Settings, get_settings
from geoglobe_api.main import create_app
from geoglobe_api.oidc import OidcError, OidcUnavailable, OidcVerifier, http_json
from geoglobe_api.repository import InMemoryRepository
from geoglobe_api.security import oidc_scopes, sign_jwt

from fake_idp import FakeIdP  # tests/ is on sys.path (rootdir conftest)

AUD = "geoglobe-api"


@pytest.fixture(scope="module")
def idp() -> Iterator[FakeIdP]:
    server = FakeIdP(audience=AUD).start()
    yield server
    server.stop()


def counting_fetch(idp: FakeIdP):
    calls: list[str] = []

    def fetch(url: str) -> dict:
        calls.append(url)
        return http_json(url)

    return fetch, calls


# ---- Verifier -----------------------------------------------------------------------


def test_verifies_a_provider_token_over_http(idp: FakeIdP):
    claims = OidcVerifier(idp.issuer, AUD).verify(idp.mint())
    assert claims["sub"] == "user-123"
    assert claims["iss"] == idp.issuer


@pytest.mark.parametrize(
    ("token_kwargs", "message"),
    [
        ({"aud": "someone-else"}, "bad audience"),
        ({"iss": "https://evil.example"}, "bad issuer"),
        ({"ttl_s": -120}, "token expired"),  # beyond the 60 s leeway
    ],
)
def test_rejects_wrong_audience_issuer_and_expired(idp: FakeIdP, token_kwargs, message):
    ttl = token_kwargs.pop("ttl_s", 300)
    with pytest.raises(OidcError, match=message):
        OidcVerifier(idp.issuer, AUD).verify(idp.mint(ttl_s=ttl, **token_kwargs))


def test_tolerates_small_clock_skew(idp: FakeIdP):
    OidcVerifier(idp.issuer, AUD).verify(idp.mint(ttl_s=-20))


def test_rejects_algorithm_confusion(idp: FakeIdP):
    """An HS256 token "signed" with the provider's public key must not verify."""
    pem = idp.private_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    forged = sign_jwt(
        {"sub": "mallory", "iss": idp.issuer, "aud": AUD, "exp": time.time() + 60},
        pem.decode(),
    )
    with pytest.raises(OidcError, match="unsupported alg"):
        OidcVerifier(idp.issuer, AUD).verify(forged)
    unsigned = jwt.encode({"sub": "mallory"}, key=None, algorithm="none")
    with pytest.raises(OidcError, match="unsupported alg"):
        OidcVerifier(idp.issuer, AUD).verify(unsigned)


def test_rejects_a_token_signed_by_another_key(idp: FakeIdP):
    other = FakeIdP(audience=AUD)  # same kid, different key, never started
    token = jwt.encode(
        {"sub": "x", "iss": idp.issuer, "aud": AUD, "exp": time.time() + 60},
        other.private_key,
        algorithm="RS256",
        headers={"kid": idp.kid},
    )
    with pytest.raises(OidcError, match="invalid token"):
        OidcVerifier(idp.issuer, AUD).verify(token)


def test_key_rotation_refetches_once_and_is_rate_limited(idp: FakeIdP):
    fetch, calls = counting_fetch(idp)
    now = [1000.0]
    verifier = OidcVerifier(idp.issuer, AUD, fetch=fetch, clock=lambda: now[0])
    verifier.verify(idp.mint())
    assert len(calls) == 2  # discovery + jwks

    # A forged kid triggers no refetch inside the rate-limit window...
    bad = jwt.encode(
        {"sub": "x", "iss": idp.issuer, "aud": AUD, "exp": time.time() + 60},
        idp.private_key,
        algorithm="RS256",
        headers={"kid": "unknown"},
    )
    with pytest.raises(OidcError, match="unknown signing key"):
        verifier.verify(bad)
    assert len(calls) == 2

    # ...and one refetch after it (the provider may really have rotated).
    now[0] += 31
    with pytest.raises(OidcError, match="unknown signing key"):
        verifier.verify(bad)
    assert len(calls) == 3


def test_supports_ec_keys_without_kid():
    key = ec.generate_private_key(ec.SECP256R1())
    jwk = json.loads(ECAlgorithm.to_jwk(key.public_key()))
    docs = {
        "https://idp.test/.well-known/openid-configuration": {
            "issuer": "https://idp.test/",  # trailing slash kept in iss, as some do
            "jwks_uri": "https://idp.test/keys",
        },
        "https://idp.test/keys": {"keys": [jwk, {"kty": "oct", "k": "c2VjcmV0", "use": "enc"}]},
    }
    verifier = OidcVerifier("https://idp.test", AUD, fetch=docs.__getitem__)
    token = jwt.encode(
        {"sub": "e", "iss": "https://idp.test/", "aud": [AUD, "other"], "exp": time.time() + 60},
        key,
        algorithm="ES256",
    )
    assert verifier.verify(token)["sub"] == "e"


def test_discovery_failures_are_unavailable_not_invalid():
    def down(url: str) -> dict:
        raise OSError("connection refused")

    with pytest.raises(OidcUnavailable):
        OidcVerifier("https://idp.test", AUD, fetch=down).verify(
            jwt.encode({"sub": "x"}, ec.generate_private_key(ec.SECP256R1()), algorithm="ES256")
        )
    mismatched = {
        "https://idp.test/.well-known/openid-configuration": {
            "issuer": "https://elsewhere.test",
            "jwks_uri": "https://idp.test/keys",
        }
    }
    with pytest.raises(OidcUnavailable, match="discovery issuer"):
        OidcVerifier("https://idp.test", AUD, fetch=mismatched.__getitem__).issuer


# ---- Scope mapping ------------------------------------------------------------------


def test_scope_mapping_defaults_and_claims():
    assert oidc_scopes({}, "scene data rag") == {"scene", "data", "rag"}
    # Entra-style scp, Keycloak realm roles, namespaced groups; unknown values ignored.
    claims = {
        "scp": "openid action",
        "realm_access": {"roles": ["offline_access", "geoglobe:mcp"]},
        "groups": ["admins"],
    }
    assert oidc_scopes(claims, "scene") == {"scene", "action", "mcp"}
    assert oidc_scopes({"roles": ["geoglobe:root"]}, "") == set()


# ---- Settings -----------------------------------------------------------------------


def test_settings_require_audience_and_https_in_production():
    with pytest.raises(ValidationError, match="OIDC_AUDIENCE"):
        Settings(oidc_issuer="https://idp.test")
    with pytest.raises(ValidationError, match="https"):
        Settings(
            environment="production",
            database_url="postgresql+psycopg://x",
            oidc_issuer="http://idp.test",
            oidc_audience=AUD,
        )
    # OIDC alone satisfies auth_required (no shared secret needed).
    Settings(auth_required=True, oidc_issuer="https://idp.test", oidc_audience=AUD)


# ---- API end to end -----------------------------------------------------------------


@pytest.fixture
def oidc_client(idp: FakeIdP, monkeypatch) -> TestClient:
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_required", True)
    monkeypatch.setattr(settings, "jwt_secret", "s" * 32)
    monkeypatch.setattr(settings, "oidc_issuer", idp.issuer)
    monkeypatch.setattr(settings, "oidc_audience", AUD)
    monkeypatch.setattr(settings, "oidc_client_id", idp.client_id)
    monkeypatch.setattr(security, "_verifiers", {})
    return TestClient(create_app(repository=InMemoryRepository()))


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def test_auth_config_is_public_and_secret_free(oidc_client: TestClient, idp: FakeIdP):
    body = oidc_client.get("/auth/config").json()
    assert body == {
        "auth_required": True,
        "oidc": {
            "issuer": idp.issuer,
            "client_id": idp.client_id,
            "audience": AUD,
            "scopes": "openid profile email",
            "token": "access",
        },
    }
    assert "s" * 32 not in json.dumps(body)


def test_full_code_flow_signs_in_to_the_api(oidc_client: TestClient, idp: FakeIdP):
    # 1. Browser → authorize (auto-consent) → redirect back with a code.
    verifier, challenge = _pkce()
    redirect_uri = "http://127.0.0.1:4173/"
    query = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": idp.client_id,
            "redirect_uri": redirect_uri,
            "scope": "openid profile",
            "state": "st",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    opener = urllib.request.build_opener(_NoRedirect)
    with pytest.raises(urllib.error.HTTPError) as redirect:
        opener.open(f"{idp.issuer}/authorize?{query}")
    location = urllib.parse.urlsplit(redirect.value.headers["location"])
    params = dict(urllib.parse.parse_qsl(location.query))
    assert params["state"] == "st"

    # 2. A wrong verifier is refused (PKCE), the right one gets tokens.
    def exchange(code_verifier: str) -> dict:
        form = urllib.parse.urlencode(
            {
                "grant_type": "authorization_code",
                "code": params["code"],
                "client_id": idp.client_id,
                "redirect_uri": redirect_uri,
                "code_verifier": code_verifier,
            }
        ).encode()
        with urllib.request.urlopen(f"{idp.issuer}/token", data=form) as resp:
            return json.loads(resp.read())

    with pytest.raises(urllib.error.HTTPError):
        exchange("wrong" * 10)
    # The failed attempt consumed the code (single use), so authorize again.
    with pytest.raises(urllib.error.HTTPError) as redirect:
        opener.open(f"{idp.issuer}/authorize?{query}")
    params = dict(
        urllib.parse.parse_qsl(urllib.parse.urlsplit(redirect.value.headers["location"]).query)
    )
    tokens = exchange(verifier)

    # 3. The access token works on the API; the id token (aud = client id) does not.
    auth = {"Authorization": f"Bearer {tokens['access_token']}"}
    ok = oidc_client.post("/query/geo", json={"dataset": "earthquakes", "limit": 1}, headers=auth)
    assert ok.status_code == 200
    wrong = {"Authorization": f"Bearer {tokens['id_token']}"}
    denied = oidc_client.post("/query/geo", json={"dataset": "earthquakes"}, headers=wrong)
    assert denied.status_code == 401
    assert "audience" in denied.json()["detail"]


def test_operator_tokens_still_work_alongside_oidc(oidc_client: TestClient):
    token = sign_jwt({"sub": "ops", "scope": "data", "exp": time.time() + 60}, "s" * 32)
    res = oidc_client.post(
        "/query/geo",
        json={"dataset": "earthquakes", "limit": 1},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200


def test_oidc_users_get_default_scopes(oidc_client: TestClient, idp: FakeIdP):
    token = idp.mint()
    ctx = security._context_from_token(token, get_settings())
    assert ctx.subject == "user-123"
    assert ctx.scopes == {"scene", "data", "rag"}  # defaults; no action/mcp


def test_unreachable_provider_is_503_not_401(oidc_client: TestClient, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "oidc_issuer", "http://127.0.0.1:9")  # discard port
    monkeypatch.setattr(security, "_verifiers", {})
    token = jwt.encode(
        {"sub": "x"}, ec.generate_private_key(ec.SECP256R1()), algorithm="ES256"
    )
    res = oidc_client.post(
        "/query/geo",
        json={"dataset": "earthquakes"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 503


# ---- Agent WebSocket ----------------------------------------------------------------


@pytest.fixture
def ws_client(oidc_client: TestClient, monkeypatch) -> TestClient:
    monkeypatch.setattr(get_settings(), "agent_llm", "demo")
    return oidc_client


def _drain(ws) -> list[dict]:
    events = []
    while True:
        event = ws.receive_json()
        events.append(event)
        if event["type"] in ("done", "error"):
            return events


def test_ws_token_in_first_message(ws_client: TestClient, idp: FakeIdP):
    with ws_client.websocket_connect("/ws/agent") as ws:
        ws.send_json({"type": "auth", "token": idp.mint()})
        assert ws.receive_json() == {"type": "ready", "data": {"subject": "user-123"}}
        ws.send_json({"query": "show earthquakes"})
        events = _drain(ws)
    assert events[-1]["type"] == "done"
    assert any(e["type"] == "patch" for e in events)


def test_ws_legacy_query_param_token_still_works(ws_client: TestClient, idp: FakeIdP):
    with ws_client.websocket_connect(f"/ws/agent?token={idp.mint()}") as ws:
        assert ws.receive_json()["type"] == "ready"


@pytest.mark.parametrize(
    "first",
    [
        {"query": "show earthquakes"},  # skipped the auth message
        {"type": "auth", "token": "not-a-jwt"},
        {"type": "auth"},
    ],
)
def test_ws_rejects_missing_or_bad_auth(ws_client: TestClient, first: dict):
    with ws_client.websocket_connect("/ws/agent") as ws:
        ws.send_json(first)
        event = ws.receive_json()
    assert event["type"] == "error"
    assert event["data"]["status"] == 401
    assert event["data"]["message"].startswith("unauthorized")
