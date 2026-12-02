"""Shared authentication and request-scoped database lifetime for protected routers."""

from collections.abc import Callable, Iterator
from typing import Annotated

from fastapi import Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer, OAuth2AuthorizationCodeBearer
from sqlalchemy.orm import Session

from app.auth.tokens import AuthenticationError, Identity
from app.config import Settings

IdentityDependency = Callable[..., Identity]
SessionDependency = Callable[..., Iterator[Session]]


def auth_dependencies(settings: Settings) -> tuple[IdentityDependency, SessionDependency]:
    security: OAuth2AuthorizationCodeBearer | HTTPBearer
    if settings.auth0_domain:
        issuer = f"https://{settings.auth0_domain}/"
        security = OAuth2AuthorizationCodeBearer(
            authorizationUrl=issuer + "authorize",
            tokenUrl=issuer + "oauth/token",
            scopes={"openid": "Sign in"},
            scheme_name="Auth0AccessToken",
            auto_error=False,
        )
    else:
        security = HTTPBearer(auto_error=False)

    def verified_identity(
        request: Request,
        credentials: Annotated[str | HTTPAuthorizationCredentials | None, Security(security)],
    ) -> Identity:
        verifier = request.app.state.token_verifier
        if verifier is None:
            raise AuthenticationError(unavailable=True)
        if len(request.headers.getlist("authorization")) != 1 or not credentials:
            raise AuthenticationError()
        token = (
            credentials.credentials
            if isinstance(credentials, HTTPAuthorizationCredentials)
            else credentials
        )
        return verifier.verify(token)

    def authenticated_session(
        request: Request,
        identity: Annotated[Identity, Security(verified_identity)],
    ) -> Iterator[Session]:
        # Any provider key fetch finishes before a DB session is opened.
        with Session(request.app.state.engine) as db:
            yield db

    return verified_identity, authenticated_session
