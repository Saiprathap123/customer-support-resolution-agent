from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, Security
from sqlalchemy.orm import Session

from app.api.dependencies import IdentityDependency, SessionDependency
from app.auth.tokens import Identity
from app.schemas.common import ErrorResponse
from app.schemas.policies import PolicySearchRequest, PolicySearchResult
from app.services.policy_retrieval import search_policy


def policy_router(identity: IdentityDependency, session: SessionDependency) -> APIRouter:
    router = APIRouter(
        tags=["Policy evidence"],
        responses={code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 503)},
    )

    @router.post("/tickets/{ticket_id}/policy-search", response_model=PolicySearchResult)
    def search(
        ticket_id: UUID,
        payload: PolicySearchRequest,
        response: Response,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
    ) -> PolicySearchResult:
        """Read applicable policy evidence. This grants no financial permissions."""
        response.headers["Cache-Control"] = "no-store"
        return search_policy(db, caller, ticket_id, payload, now=datetime.now(UTC))

    return router
