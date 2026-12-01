"""Verify access tokens using a fixed Auth0 issuer and the provider's cached public keys."""

import jwt
from jwt import PyJWKClient, PyJWKSet, PyJWTError
from jwt.exceptions import PyJWKClientConnectionError, PyJWKClientError
from pydantic import BaseModel, ConfigDict

from app.config import Settings


class Identity(BaseModel):
    model_config = ConfigDict(frozen=True)

    subject: str
    issuer: str


class AuthenticationError(Exception):
    def __init__(self, *, unavailable: bool = False) -> None:
        self.status = 503 if unavailable else 401
        self.retryable = unavailable
        self.code = "AUTH_UNAVAILABLE" if unavailable else "INVALID_ACCESS_TOKEN"
        self.message = (
            "Authentication is unavailable" if unavailable else "Valid access token required"
        )
        super().__init__(self.message)


class _Auth0Keys(PyJWKClient):
    """Translate provider metadata failures without changing SDK caching or locking."""

    def get_jwk_set(self, refresh: bool = False) -> PyJWKSet:
        try:
            keys = super().get_jwk_set(refresh)
            if not any(
                key.key_type == "RSA"
                and key.algorithm_name == "RS256"
                and key.public_key_use in (None, "sig")
                and key.key_id
                for key in keys.keys
            ):
                raise ValueError("No usable signing keys")
            return keys
        except PyJWKClientConnectionError:
            raise AuthenticationError(unavailable=True) from None
        except (PyJWTError, ValueError, TypeError, KeyError, OSError, RecursionError):
            if self.jwk_set_cache is not None:
                self.jwk_set_cache.put(None)
            raise AuthenticationError(unavailable=True) from None


class TokenVerifier:
    def __init__(self, settings: Settings) -> None:
        if not settings.auth0_domain or not settings.auth0_audience:
            raise ValueError("Auth0 configuration is required")
        self.issuer = f"https://{settings.auth0_domain}/"
        self.audience = settings.auth0_audience
        self.keys = _Auth0Keys(
            self.issuer + ".well-known/jwks.json",
            timeout=3,
            lifespan=300,
            cooldown_duration=30,
            cache_keys=False,
        )

    def verify(self, token: str) -> Identity:
        if not token or len(token) > 16_384:
            raise AuthenticationError()
        try:
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            if (
                header.get("alg") != "RS256"
                or not isinstance(kid, str)
                or not 1 <= len(kid) <= 200
                or header.get("crit")
            ):
                raise AuthenticationError()
            key = self.keys.get_signing_key(kid)
            if key.key_type != "RSA" or key.algorithm_name != "RS256":
                raise AuthenticationError()
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                issuer=self.issuer,
                audience=self.audience,
                leeway=30,
                options={"require": ["iss", "aud", "sub", "exp", "iat"]},
            )
            if any(type(claims[field]) is not int for field in ("exp", "iat")) or (
                "nbf" in claims and type(claims["nbf"]) is not int
            ):
                raise AuthenticationError()
            subject = claims["sub"]
            if not isinstance(subject, str) or not 1 <= len(subject) <= 200:
                raise AuthenticationError()
            return Identity(subject=subject, issuer=self.issuer)
        except (PyJWKClientError, PyJWTError, ValueError, TypeError):
            raise AuthenticationError() from None
