from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, Security
from sqlalchemy.orm import Session

from app.api.dependencies import IdentityDependency, SessionDependency
from app.auth.tokens import Identity
from app.config import Settings
from app.providers.client import MockProviderClient
from app.schemas.common import ErrorResponse
from app.schemas.investigation import InvestigationResult
from app.services.investigation import investigate_ticket


def investigation_router(
    settings: Settings, identity: IdentityDependency, session: SessionDependency
) -> APIRouter:
    router = APIRouter(
        tags=["Case investigation"],
        responses={code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 503)},
    )

    def provider() -> Iterator[MockProviderClient]:
        with MockProviderClient(
            base_url=settings.mock_provider_base_url,
            timeout_seconds=settings.mock_provider_timeout_seconds,
        ) as client:
            yield client

    @router.get("/tickets/{ticket_id}/investigation", response_model=InvestigationResult)
    def investigate(
        ticket_id: UUID,
        response: Response,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
        client: Annotated[MockProviderClient, Depends(provider)],
    ) -> InvestigationResult:
        """Read current recorded facts and a separate provider observation; no financial action."""
        response.headers["Cache-Control"] = "no-store"
        return investigate_ticket(db, caller, ticket_id, client)

    return router
