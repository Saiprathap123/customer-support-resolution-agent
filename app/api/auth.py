from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, Security
from sqlalchemy.orm import Session

from app.api.dependencies import IdentityDependency, SessionDependency
from app.auth.access import AccessContext, OrderSummary, read_order, resolve_access
from app.auth.tokens import Identity
from app.schemas.common import ErrorResponse


def auth_router(
    verified_identity: IdentityDependency,
    authenticated_session: SessionDependency,
) -> APIRouter:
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
        responses={code: {"model": ErrorResponse} for code in (401, 403, 404, 422, 503)},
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
