from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, Security
from sqlalchemy.orm import Session

from app.api.dependencies import IdentityDependency, SessionDependency
from app.auth.tokens import Identity
from app.schemas.common import ErrorResponse
from app.schemas.tickets import TicketCreate, TicketPage, TicketQuery, TicketView
from app.services.tickets import create_ticket, get_ticket, list_tickets


def ticket_router(
    verified_identity: IdentityDependency,
    authenticated_session: SessionDependency,
) -> APIRouter:
    router = APIRouter(
        prefix="/tickets",
        tags=["Tickets"],
        responses={code: {"model": ErrorResponse} for code in (400, 401, 403, 404, 422, 503)},
    )

    @router.post("", status_code=201, response_model=TicketView)
    def create(
        payload: TicketCreate,
        response: Response,
        identity: Annotated[Identity, Security(verified_identity)],
        db: Annotated[Session, Depends(authenticated_session)],
    ) -> TicketView:
        """Record a permitted order issue; this does not approve or execute a refund."""
        with db.begin():
            result = create_ticket(db, identity, payload)
        response.headers["Location"] = f"/tickets/{result.id}"
        response.headers["Cache-Control"] = "no-store"
        return result

    @router.get("", response_model=TicketPage)
    def listing(
        query: Annotated[TicketQuery, Query()],
        response: Response,
        identity: Annotated[Identity, Security(verified_identity)],
        db: Annotated[Session, Depends(authenticated_session)],
    ) -> TicketPage:
        response.headers["Cache-Control"] = "no-store"
        return list_tickets(db, identity, query)

    @router.get("/{ticket_id}", response_model=TicketView)
    def detail(
        ticket_id: UUID,
        response: Response,
        identity: Annotated[Identity, Security(verified_identity)],
        db: Annotated[Session, Depends(authenticated_session)],
    ) -> TicketView:
        response.headers["Cache-Control"] = "no-store"
        return get_ticket(db, identity, ticket_id)

    return router
