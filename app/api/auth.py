from typing import Annotated

from fastapi import APIRouter, Request, Response, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer, OAuth2AuthorizationCodeBearer

from app.auth.tokens import AuthenticationError, Identity
from app.config import Settings
from app.schemas.common import ErrorResponse


def auth_router(settings: Settings) -> APIRouter:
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

    router = APIRouter(prefix="/auth", tags=["Authentication"])

    @router.get(
        "/me",
        response_model=Identity,
        responses={
            401: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
        },
    )
    def me(
        response: Response,
        identity: Annotated[Identity, Security(verified_identity)],
    ) -> Identity:
        """Return verified identity only; this grants no business permissions."""
        response.headers["Cache-Control"] = "no-store"
        return identity

    return router
