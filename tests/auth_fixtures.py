"""Offline RSA/Auth0 fixtures shared by unit and HTTP/database integration tests."""

import io
import json
import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.config import Settings


@pytest.fixture(scope="session")
def rsa_keys():
    return [rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2)]


@pytest.fixture
def auth_settings(settings: Settings) -> Settings:
    return Settings(
        _env_file=None,
        database_url=settings.database_url,
        environment="test",
        auth0_domain="test-tenant.us.auth0.com",
        auth0_audience="https://support-resolution.example/api",
    )


@pytest.fixture
def signed_token(rsa_keys):
    def create(changes=None, headers=None, key=None, remove=()):
        now = int(time.time())
        claims = {
            "iss": "https://test-tenant.us.auth0.com/",
            "aud": "https://support-resolution.example/api",
            "sub": "auth0|test-user",
            "iat": now,
            "exp": now + 300,
        }
        claims.update(changes or {})
        for field in remove:
            claims.pop(field, None)
        return jwt.encode(
            claims, key or rsa_keys[0], algorithm="RS256", headers=headers or {"kid": "key-1"}
        )

    return create


@pytest.fixture
def jwks_server(monkeypatch, rsa_keys):
    key = jwt.algorithms.RSAAlgorithm.to_jwk(rsa_keys[0].public_key(), as_dict=True)
    key.update({"kid": "key-1", "use": "sig", "alg": "RS256"})
    server = SimpleNamespace(payload={"keys": [key]}, error=None, requests=[])

    class Opener:
        def open(self, request, timeout):
            server.requests.append(request.full_url)
            assert request.full_url == "https://test-tenant.us.auth0.com/.well-known/jwks.json"
            assert timeout <= 5
            if server.error:
                raise server.error
            data = (
                server.payload
                if isinstance(server.payload, bytes)
                else json.dumps(server.payload).encode()
            )
            return io.BytesIO(data)

    monkeypatch.setattr("jwt.jwks_client.urllib.request.build_opener", lambda *handlers: Opener())
    return server
