"""A tiny OpenID Connect provider for tests and local sign-in demos.

It implements just enough of the spec to exercise the real flow end to end:
discovery, JWKS, Authorization Code + PKCE (S256) with automatic consent, the token
endpoint (with CORS, as SPA-friendly providers do) and end-session. Tokens are RS256.

Never use it for anything real: anyone who can reach it is signed in.

Run standalone for a manual browser test:

    python tests/fake_idp.py --port 9400 --audience geoglobe-api --client-id geoglobe-web
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm


class FakeIdP:
    def __init__(
        self,
        audience: str = "geoglobe-api",
        client_id: str = "geoglobe-web",
        port: int = 0,
        user: dict[str, Any] | None = None,
    ) -> None:
        self.audience = audience
        self.client_id = client_id
        self.user = user or {"sub": "user-123", "name": "Ada Lovelace", "email": "ada@example.test"}
        self.kid = "key-1"
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self._codes: dict[str, dict[str, Any]] = {}
        self._server = ThreadingHTTPServer(("127.0.0.1", port), self._handler())
        self.issuer = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread: threading.Thread | None = None

    # --- token minting ---------------------------------------------------------------

    def jwks(self) -> dict[str, Any]:
        jwk = json.loads(RSAAlgorithm.to_jwk(self.private_key.public_key()))
        jwk.update({"kid": self.kid, "use": "sig", "alg": "RS256"})
        return {"keys": [jwk]}

    def discovery(self) -> dict[str, Any]:
        return {
            "issuer": self.issuer,
            "authorization_endpoint": f"{self.issuer}/authorize",
            "token_endpoint": f"{self.issuer}/token",
            "jwks_uri": f"{self.issuer}/jwks",
            "end_session_endpoint": f"{self.issuer}/logout",
            "response_types_supported": ["code"],
            "code_challenge_methods_supported": ["S256"],
            "id_token_signing_alg_values_supported": ["RS256"],
        }

    def mint(self, ttl_s: float = 300, **claims: Any) -> str:
        now = int(time.time())
        payload = {
            "iss": self.issuer,
            "aud": self.audience,
            "iat": now,
            "exp": now + int(ttl_s),
            **self.user,
            **claims,
        }
        return jwt.encode(payload, self.private_key, algorithm="RS256", headers={"kid": self.kid})

    # --- server ----------------------------------------------------------------------

    def start(self) -> FakeIdP:
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        idp = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None:  # keep test output clean
                pass

            def _json(self, status: int, body: dict[str, Any]) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("access-control-allow-origin", "*")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_OPTIONS(self) -> None:  # CORS preflight
                self.send_response(204)
                self.send_header("access-control-allow-origin", "*")
                self.send_header("access-control-allow-methods", "GET, POST")
                self.send_header("access-control-allow-headers", "content-type")
                self.end_headers()

            def do_GET(self) -> None:
                url = urllib.parse.urlsplit(self.path)
                q = dict(urllib.parse.parse_qsl(url.query))
                if url.path == "/.well-known/openid-configuration":
                    return self._json(200, idp.discovery())
                if url.path == "/jwks":
                    return self._json(200, idp.jwks())
                if url.path == "/authorize":
                    return self._authorize(q)
                if url.path == "/logout":
                    target = q.get("post_logout_redirect_uri", "/")
                    self.send_response(302)
                    self.send_header("location", target)
                    self.end_headers()
                    return None
                return self._json(404, {"error": "not_found"})

            def _authorize(self, q: dict[str, str]) -> None:
                if q.get("response_type") != "code" or q.get("client_id") != idp.client_id:
                    return self._json(400, {"error": "invalid_request"})
                if q.get("code_challenge_method") != "S256" or not q.get("code_challenge"):
                    return self._json(400, {"error": "pkce_required"})
                code = secrets.token_urlsafe(16)
                idp._codes[code] = q
                params = {"code": code, "state": q.get("state", "")}
                self.send_response(302)
                self.send_header(
                    "location", f"{q['redirect_uri']}?{urllib.parse.urlencode(params)}"
                )
                self.end_headers()
                return None

            def do_POST(self) -> None:
                if urllib.parse.urlsplit(self.path).path != "/token":
                    return self._json(404, {"error": "not_found"})
                length = int(self.headers.get("content-length", "0"))
                form = dict(urllib.parse.parse_qsl(self.rfile.read(length).decode()))
                req = idp._codes.pop(form.get("code", ""), None)
                if (
                    req is None
                    or form.get("grant_type") != "authorization_code"
                    or form.get("client_id") != idp.client_id
                    or form.get("redirect_uri") != req["redirect_uri"]
                ):
                    return self._json(400, {"error": "invalid_grant"})
                digest = hashlib.sha256(form.get("code_verifier", "").encode()).digest()
                challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
                if challenge != req["code_challenge"]:
                    return self._json(400, {"error": "invalid_grant", "detail": "pkce"})
                nonce = {"nonce": req["nonce"]} if req.get("nonce") else {}
                return self._json(
                    200,
                    {
                        "token_type": "Bearer",
                        "expires_in": 300,
                        "access_token": idp.mint(scope=req.get("scope", "")),
                        "id_token": idp.mint(aud=idp.client_id, **nonce),
                    },
                )

        return Handler


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", type=int, default=9400)
    ap.add_argument("--audience", default="geoglobe-api")
    ap.add_argument("--client-id", default="geoglobe-web")
    args = ap.parse_args()
    idp = FakeIdP(audience=args.audience, client_id=args.client_id, port=args.port)
    print(f"fake OIDC provider at {idp.issuer} (client_id={args.client_id}, aud={args.audience})")
    idp._server.serve_forever()
