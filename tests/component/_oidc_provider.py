"""A real OpenID Connect provider on a local HTTP server for component tests.

Discovery, JWKS, token and userinfo endpoints answer over genuine HTTP and
every ID token is signed with a real RSA key, so Progress's relying-party code
runs against authentic protocol responses; the provider is the mocked boundary
(``pytest-httpserver``), nothing inside Progress is.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime
import hashlib
import json
from typing import Any
from urllib.parse import parse_qs, urlparse

from cryptography.hazmat.primitives.asymmetric import rsa
import jwt
from pytest_httpserver import HTTPServer
from werkzeug.wrappers import Request, Response

POCKET_ID_DOCS = "https://pocket-id.org/docs"


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def base64url_uint(value: int) -> str:
    return base64.urlsafe_b64encode(value.to_bytes((value.bit_length() + 7) // 8, "big")).rstrip(b"=").decode()


class MiniOidcProvider:
    """Authorization server with the code flow Progress uses.

    ``authorize`` plays the end user: given the authorization URL Progress
    redirected to, it issues a code bound to that request's PKCE challenge,
    nonce and redirect URI, and returns the callback URL the provider would
    send the browser to. The token endpoint then checks client authentication,
    the redirect URI and the PKCE verifier before minting tokens.
    """

    def __init__(self, httpserver: HTTPServer, *, pocket_id: bool = False) -> None:
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = "mini-key-1"
        self.issuer = httpserver.url_for("/").rstrip("/")
        self.client_id = "progress-client"
        self.client_secret = "mini-secret"
        self.users: dict[str, dict[str, Any]] = {}
        self.id_token_overrides: dict[str, Any] = {}
        self.signing_key: Any = self.private_key
        self.signing_alg = "RS256"
        self.token_requests: list[dict[str, Any]] = []
        self.codes: dict[str, dict[str, str]] = {}
        self.access_tokens: dict[str, str] = {}
        self._serial = 0
        document: dict[str, Any] = {
            "issuer": self.issuer,
            "authorization_endpoint": f"{self.issuer}/authorize",
            "token_endpoint": f"{self.issuer}/token",
            "userinfo_endpoint": f"{self.issuer}/userinfo",
            "jwks_uri": f"{self.issuer}/.well-known/jwks.json",
            "end_session_endpoint": f"{self.issuer}/end-session",
            "scopes_supported": ["openid", "profile", "email", "groups"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post", "none"],
            "code_challenge_methods_supported": ["S256"],
        }
        if pocket_id:
            document["service_documentation"] = POCKET_ID_DOCS
        httpserver.expect_request("/.well-known/openid-configuration").respond_with_json(document)
        httpserver.expect_request("/.well-known/jwks.json").respond_with_json({"keys": [self.public_jwk]})
        httpserver.expect_request("/token", method="POST").respond_with_handler(self._token)
        httpserver.expect_request("/userinfo").respond_with_handler(self._userinfo)

    @property
    def public_jwk(self) -> dict[str, Any]:
        numbers = self.private_key.public_key().public_numbers()
        return {
            "kty": "RSA",
            "n": base64url_uint(numbers.n),
            "e": base64url_uint(numbers.e),
            "kid": self.kid,
            "use": "sig",
            "alg": "RS256",
        }

    def add_user(self, sub: str, **claims: Any) -> None:
        self.users[sub] = claims

    def authorize(self, authorization_url: str, sub: str, *, nonce: str | None = None) -> str:
        """The callback URL the provider sends the browser to after ``sub`` signs in."""
        query = parse_qs(urlparse(authorization_url).query)
        self._serial += 1
        code = f"code-{self._serial}"
        self.codes[code] = {
            "challenge": query["code_challenge"][0],
            "method": query["code_challenge_method"][0],
            "nonce": nonce if nonce is not None else query["nonce"][0],
            "sub": sub,
            "redirect_uri": query["redirect_uri"][0],
        }
        return f"{query['redirect_uri'][0]}?code={code}&state={query['state'][0]}&iss={self.issuer}"

    def _token(self, request: Request) -> Response:
        form = {key: values[0] for key, values in request.form.lists()}
        self.token_requests.append({"form": form, "authorization": request.headers.get("Authorization")})
        code = self.codes.get(form.get("code", ""))
        failure = self._check(form, request, code)
        if failure or code is None:
            return Response(json.dumps({"error": "invalid_grant", "error_description": failure}), status=400)
        del self.codes[form["code"]]
        access = f"access-{self._serial}"
        self.access_tokens[access] = code["sub"]
        return Response(
            json.dumps(
                {
                    "access_token": access,
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "refresh_token": "provider-refresh",
                    "id_token": self._id_token(code),
                }
            )
        )

    def _check(self, form: dict[str, str], request: Request, code: dict[str, str] | None) -> str:
        if form.get("grant_type") != "authorization_code" or code is None:
            return "unknown code"
        presented = request.headers.get("Authorization", "")
        if self.client_secret:
            expected = "Basic " + base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
            if presented != expected:
                return "client authentication failed"
        elif presented or form.get("client_id") != self.client_id:
            return "public client must identify itself without credentials"
        if form.get("redirect_uri") != code["redirect_uri"]:
            return "redirect_uri mismatch"
        verifier = form.get("code_verifier", "")
        if code["method"] != "S256" or len(verifier) < 43 or pkce_challenge(verifier) != code["challenge"]:
            return "PKCE verification failed"
        return ""

    def _id_token(self, code: dict[str, str]) -> str:
        now = int(datetime.now(UTC).timestamp())
        claims = {
            "iss": self.issuer,
            "sub": code["sub"],
            "aud": self.client_id,
            "exp": now + 3600,
            "iat": now,
            "nonce": code["nonce"],
            "amr": ["phr"],
            **self.users.get(code["sub"], {}),
            **self.id_token_overrides,
        }
        return jwt.encode(claims, self.signing_key, algorithm=self.signing_alg, headers={"kid": self.kid})

    def _userinfo(self, request: Request) -> Response:
        presented = request.headers.get("Authorization", "")
        sub = self.access_tokens.get(presented.removeprefix("Bearer "))
        if not presented.startswith("Bearer ") or sub is None:
            return Response(json.dumps({"error": "invalid_token"}), status=401)
        return Response(json.dumps({"sub": sub, **self.users.get(sub, {})}))
