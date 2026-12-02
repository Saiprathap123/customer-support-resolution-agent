from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer, OAuth2AuthorizationCodeBearer
from sqlalchemy.orm import Session

from app.auth.access import AccessContext, OrderSummary, read_order, resolve_access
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

    def authenticated_session(
        request: Request,
        identity: Annotated[Identity, Security(verified_identity)],
    ) -> Iterator[Session]:
        # Authentication (including any key fetch) completes before a session is created.
        with Session(request.app.state.engine) as db:
            yield db

    router = APIRouter()

    @router.get(
        "/auth/me",
        tags=["Authentication"],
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

    @router.get(
        "/auth/access",
        response_model=AccessContext,
        tags=["Authentication"],
        responses={code: {"model": ErrorResponse} for code in (401, 403, 503)},
    )
    def access(
        response: Response,
        identity: Annotated[Identity, Security(verified_identity)],
        db: Annotated[Session, Depends(authenticated_session)],
    ) -> AccessContext:
        response.headers["Cache-Control"] = "no-store"
        return resolve_access(db, identity)

    @router.get(
        "/orders/{order_id}",
        response_model=OrderSummary,
        tags=["Orders"],
        responses={code: {"model": ErrorResponse} for code in (401, 403, 404, 503)},
    )
    def order(
        order_id: UUID,
        response: Response,
        identity: Annotated[Identity, Security(verified_identity)],
        db: Annotated[Session, Depends(authenticated_session)],
    ) -> OrderSummary:
        response.headers["Cache-Control"] = "no-store"
        return read_order(db, identity, order_id)

    return router
