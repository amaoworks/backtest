import base64
import hashlib
import threading
import time
from typing import Any

import uvicorn
from authlib.jose import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route


class OidcProvider:
    def __init__(
        self, client_id: str = "backtest", client_secret: str = "backtest-secret"
    ) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.private_pem = self.key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        self.user: dict[str, Any] = {
            "sub": "alice",
            "username": "alice",
            "name": "Alice",
            "email": "alice@example.com",
            "groups": ["backtest"],
        }
        self.codes: dict[str, dict[str, Any]] = {}
        self.issuer = ""
        self.challenges: list[str] = []
        self.server: uvicorn.Server | None = None
        self.port = 0

    def login_as(
        self,
        sub: str,
        *,
        groups: list[str] | None = None,
        username: str | None = None,
    ) -> None:
        self.user = {
            "sub": sub,
            "username": username or sub,
            "name": username or sub,
            "email": f"{sub}@example.com",
            "groups": groups if groups is not None else ["backtest"],
        }

    def start(self, host: str = "127.0.0.1", advertise_host: str | None = None) -> str:
        import socket

        with socket.socket() as sock:
            sock.bind((host, 0))
            self.port = sock.getsockname()[1]
        visible = advertise_host or ("127.0.0.1" if host == "0.0.0.0" else host)
        self.issuer = f"http://{visible}:{self.port}"
        app = Starlette(
            routes=[
                Route("/.well-known/openid-configuration", self.discovery),
                Route("/jwks", self.jwks),
                Route("/authorize", self.authorize),
                Route("/token", self.token, methods=["POST"]),
                Route("/userinfo", self.userinfo),
                Route("/end-session", self.end_session),
            ]
        )
        config = uvicorn.Config(app, host=host, port=self.port, log_level="warning")
        self.server = uvicorn.Server(config)
        thread = threading.Thread(target=self.server.run, daemon=True)
        thread.start()
        for _ in range(50):
            if self.server.started:
                return self.issuer
            time.sleep(0.05)
        raise RuntimeError("OIDC provider did not start")

    def stop(self) -> None:
        if self.server is not None:
            self.server.should_exit = True

    def discovery(self, _request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "issuer": self.issuer,
                "authorization_endpoint": f"{self.issuer}/authorize",
                "token_endpoint": f"{self.issuer}/token",
                "jwks_uri": f"{self.issuer}/jwks",
                "userinfo_endpoint": f"{self.issuer}/userinfo",
                "end_session_endpoint": f"{self.issuer}/end-session",
                "response_types_supported": ["code"],
                "subject_types_supported": ["public"],
                "id_token_signing_alg_values_supported": ["RS256"],
                "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": ["client_secret_post"],
            }
        )

    def jwks(self, _request: Request) -> JSONResponse:
        numbers = self.key.public_key().public_numbers()
        return JSONResponse(
            {
                "keys": [
                    {
                        "kty": "RSA",
                        "use": "sig",
                        "alg": "RS256",
                        "kid": "test",
                        "n": _b64(numbers.n),
                        "e": _b64(numbers.e),
                    }
                ]
            }
        )

    def authorize(self, request: Request) -> Response:
        challenge = request.query_params.get("code_challenge")
        method = request.query_params.get("code_challenge_method")
        if not challenge or method != "S256" or not request.query_params.get("state"):
            return JSONResponse({"error": "missing pkce or state"}, status_code=400)
        if not request.query_params.get("nonce"):
            return JSONResponse({"error": "missing nonce"}, status_code=400)
        self.challenges.append(challenge)
        code = secrets_token()
        self.codes[code] = {
            "challenge": challenge,
            "nonce": request.query_params["nonce"],
            "redirect": request.query_params.get("redirect_uri"),
            "user": dict(self.user),
        }
        location = f"{request.query_params['redirect_uri']}?code={code}&state={request.query_params['state']}"
        return RedirectResponse(location, status_code=302)

    async def token(self, request: Request) -> JSONResponse:
        form = await request.form()
        if (
            form.get("client_id") != self.client_id
            or form.get("client_secret") != self.client_secret
        ):
            return JSONResponse({"error": "invalid_client"}, status_code=401)
        saved = self.codes.pop(str(form.get("code")), None)
        verifier = str(form.get("code_verifier") or "")
        if saved is None or _s256(verifier) != saved["challenge"]:
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        if form.get("redirect_uri") != saved["redirect"]:
            return JSONResponse({"error": "redirect_mismatch"}, status_code=400)
        user = saved["user"]
        now = int(time.time())
        claims = {
            "iss": self.issuer,
            "sub": user["sub"],
            "aud": self.client_id,
            "exp": now + 600,
            "iat": now,
            "nonce": saved["nonce"],
            "preferred_username": user["username"],
            "name": user["name"],
            "email": user["email"],
            "groups": user["groups"],
        }
        token = jwt.encode({"alg": "RS256", "kid": "test"}, claims, self.private_pem)
        encoded = token.decode() if isinstance(token, bytes) else str(token)
        return JSONResponse(
            {
                "access_token": "access-" + user["sub"],
                "token_type": "Bearer",
                "expires_in": 600,
                "id_token": encoded,
            }
        )

    def userinfo(self, _request: Request) -> JSONResponse:
        return JSONResponse(self.user)

    def end_session(self, request: Request) -> RedirectResponse:
        target = request.query_params.get("post_logout_redirect_uri") or self.issuer
        return RedirectResponse(target, status_code=302)


def secrets_token() -> str:
    import secrets

    return secrets.token_urlsafe(24)


def _b64(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
