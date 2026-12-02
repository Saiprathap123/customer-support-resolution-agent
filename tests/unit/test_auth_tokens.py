import base64
import json
import time
from urllib.error import URLError

import jwt
import pytest

from app.auth.tokens import AuthenticationError, TokenVerifier


def test_valid_token_returns_only_verified_identity(auth_settings, jwks_server, signed_token):
    identity = TokenVerifier(auth_settings).verify(
        signed_token({"role": "reviewer", "email": "private"})
    )
    assert identity.model_dump() == {
        "subject": "auth0|test-user",
        "issuer": "https://test-tenant.us.auth0.com/",
    }


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "https://test-tenant.us.auth0.com/api/v2/"},
        {"aud": "frontend-client-id"},
        {"iss": "https://other-tenant.us.auth0.com/"},
        {"exp": 1},
        {"iat": 9999999999},
        {"nbf": 9999999999},
        {"sub": ""},
        {"sub": "x" * 201},
        {"exp": str(int(time.time()) + 1000)},
    ],
)
def test_invalid_claims_are_rejected(auth_settings, jwks_server, signed_token, claims):
    with pytest.raises(AuthenticationError) as error:
        TokenVerifier(auth_settings).verify(signed_token(claims))
    assert error.value.status == 401


def test_wrong_signature_is_rejected(auth_settings, jwks_server, signed_token, rsa_keys):
    with pytest.raises(AuthenticationError) as error:
        TokenVerifier(auth_settings).verify(signed_token(key=rsa_keys[1]))
    assert error.value.status == 401


@pytest.mark.parametrize(
    "header",
    [
        {"alg": "HS256", "kid": "key-1"},
        {"alg": "none", "kid": "key-1"},
        {"alg": "RS256", "kid": ["key-1"]},
        {"alg": "RS256"},
        {"alg": "RS256", "kid": "key-1", "crit": ["unsupported"]},
    ],
)
def test_bad_headers_fail_before_any_key_request(auth_settings, jwks_server, header):
    encoded = base64.urlsafe_b64encode(json.dumps(header).encode()).decode().rstrip("=")
    with pytest.raises(AuthenticationError):
        TokenVerifier(auth_settings).verify(encoded + ".e30.c2ln")
    assert jwks_server.requests == []


def test_token_header_cannot_redirect_key_fetch(auth_settings, jwks_server, signed_token):
    TokenVerifier(auth_settings).verify(
        signed_token(
            headers={
                "kid": "key-1",
                "jku": "https://attacker.invalid/keys",
            }
        )
    )
    assert jwks_server.requests == ["https://test-tenant.us.auth0.com/.well-known/jwks.json"]


def test_keys_are_cached_and_unknown_ids_have_a_refresh_cooldown(
    auth_settings,
    jwks_server,
    signed_token,
):
    verifier = TokenVerifier(auth_settings)
    verifier.verify(signed_token())
    verifier.verify(signed_token())
    for index in range(5):
        with pytest.raises(AuthenticationError):
            verifier.verify(signed_token(headers={"kid": f"unknown-{index}"}))
    assert len(jwks_server.requests) == 1


def test_provider_outage_fails_closed_with_retryable_service_error(
    auth_settings,
    jwks_server,
    signed_token,
):
    jwks_server.error = URLError("private provider details")
    with pytest.raises(AuthenticationError) as error:
        TokenVerifier(auth_settings).verify(signed_token())
    assert error.value.status == 503
    assert error.value.retryable
    assert "private" not in str(error.value)


@pytest.mark.parametrize("field", ["iss", "aud", "sub", "exp", "iat"])
def test_required_claim_cannot_be_missing(auth_settings, jwks_server, signed_token, field):
    with pytest.raises(AuthenticationError) as error:
        TokenVerifier(auth_settings).verify(signed_token(remove=[field]))
    assert error.value.status == 401


@pytest.mark.parametrize("value", [float("inf"), float("nan"), True, None])
def test_invalid_numeric_dates_are_rejected(auth_settings, jwks_server, signed_token, value):
    with pytest.raises(AuthenticationError) as error:
        TokenVerifier(auth_settings).verify(signed_token({"exp": value}))
    assert error.value.status == 401


@pytest.mark.parametrize("token", ["", "opaque", "a.b.c", "x" * 16_385])
def test_malformed_and_oversized_tokens_do_not_fetch_keys(auth_settings, jwks_server, token):
    with pytest.raises(AuthenticationError):
        TokenVerifier(auth_settings).verify(token)
    assert not jwks_server.requests


def test_auth0_multi_audience_access_token(auth_settings, jwks_server, signed_token):
    identity = TokenVerifier(auth_settings).verify(
        signed_token(
            {
                "aud": [
                    auth_settings.auth0_audience,
                    "https://test-tenant.us.auth0.com/userinfo",
                ]
            }
        )
    )
    assert identity.subject == "auth0|test-user"


def test_expired_key_cache_fetches_rotated_keys(
    auth_settings,
    jwks_server,
    signed_token,
    rsa_keys,
    monkeypatch,
):
    verifier = TokenVerifier(auth_settings)
    verifier.verify(signed_token())
    key = jwt.algorithms.RSAAlgorithm.to_jwk(rsa_keys[1].public_key(), as_dict=True)
    key.update({"kid": "key-2", "use": "sig", "alg": "RS256"})
    jwks_server.payload = {"keys": [key]}
    real_monotonic = time.monotonic
    monkeypatch.setattr("jwt.jwks_client.time.monotonic", lambda: real_monotonic() + 301)
    verifier.verify(signed_token(key=rsa_keys[1], headers={"kid": "key-2"}))
    with pytest.raises(AuthenticationError):
        verifier.verify(signed_token())
    assert len(jwks_server.requests) == 2


@pytest.mark.parametrize("payload", [[], {"keys": []}, {"keys": "invalid"}])
def test_malformed_provider_keys_are_service_errors(
    auth_settings, jwks_server, signed_token, payload
):
    jwks_server.payload = payload
    with pytest.raises(AuthenticationError) as error:
        TokenVerifier(auth_settings).verify(signed_token())
    assert error.value.status == 503


def test_deeply_nested_header_is_an_invalid_token(auth_settings, jwks_server):
    header = b'{"alg":"RS256","kid":' + b"[" * 5000 + b"0" + b"]" * 5000 + b"}"
    token = base64.urlsafe_b64encode(header).decode().rstrip("=") + ".e30.c2ln"
    with pytest.raises(AuthenticationError) as error:
        TokenVerifier(auth_settings).verify(token)
    assert error.value.status == 401
    assert not jwks_server.requests


def test_deeply_nested_provider_json_is_a_service_error(auth_settings, jwks_server, signed_token):
    jwks_server.payload = b'{"keys":' + b"[" * 5000 + b"0" + b"]" * 5000 + b"}"
    with pytest.raises(AuthenticationError) as error:
        TokenVerifier(auth_settings).verify(signed_token())
    assert error.value.status == 503
