from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, Security
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.dependencies import IdentityDependency, SessionDependency
from app.auth.tokens import Identity
from app.config import Settings
from app.db.models import RefundStatus
from app.providers.client import MockProviderClient
from app.schemas.common import ErrorResponse
from app.schemas.refunds import RefundCommand, RefundView
from app.schemas.tickets import TicketView
from app.services.refund_workflow import execute_refund, reconcile_refund, retry_refund
from app.services.refunds import DispatchPlan, get_refund
from app.services.ticket_completion import sync_refund_ticket


def _response(result: DispatchPlan, response: Response) -> RefundView | JSONResponse:
    if result.error:
        return JSONResponse(
            status_code=409,
            content=ErrorResponse(
                error_code=result.error,
                retryable=False,
                message="Refund command blocked; inspect approval and operation state",
            ).model_dump(),
            headers={"Cache-Control": "no-store"},
        )
    if result.operation is None:
        raise RuntimeError("Successful refund command requires an operation")
    response.status_code = (
        202
        if result.operation.status not in (RefundStatus.SUCCEEDED, RefundStatus.FAILED)
        else 201
        if result.created
        else 200
    )
    response.headers["Location"] = f"/refund-operations/{result.operation.id}"
    response.headers["Cache-Control"] = "no-store"
    return result.operation


def refund_router(
    settings: Settings, identity: IdentityDependency, session: SessionDependency
) -> APIRouter:
    router = APIRouter(
        tags=["Refund execution"],
        responses={code: {"model": ErrorResponse} for code in (400, 401, 403, 404, 409, 422, 503)},
    )

    def provider() -> Iterator[MockProviderClient]:
        with MockProviderClient(
            base_url=settings.mock_provider_base_url,
            timeout_seconds=settings.mock_provider_timeout_seconds,
        ) as client:
            yield client

    @router.post(
        "/proposals/{proposal_id}/refund-operations",
        response_model=RefundView,
        responses={201: {"model": RefundView}, 202: {"model": RefundView}},
    )
    def execute(
        proposal_id: UUID,
        payload: RefundCommand,
        response: Response,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
        client: Annotated[MockProviderClient, Depends(provider)],
    ) -> RefundView | JSONResponse:
        """Execute an exact approved proposal. Replays never create another payment write."""
        return _response(execute_refund(db, caller, proposal_id, payload, client), response)

    @router.get("/refund-operations/{operation_id}", response_model=RefundView)
    def inspect(
        operation_id: UUID,
        response: Response,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
    ) -> RefundView:
        response.headers["Cache-Control"] = "no-store"
        return get_refund(db, caller, operation_id)

    @router.post(
        "/refund-operations/{operation_id}/reconcile",
        response_model=RefundView,
        responses={202: {"model": RefundView}},
    )
    def reconcile(
        operation_id: UUID,
        response: Response,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
        client: Annotated[MockProviderClient, Depends(provider)],
    ) -> RefundView | JSONResponse:
        """Look up the original key. This command never sends a payment write."""
        return _response(reconcile_refund(db, caller, operation_id, client), response)

    @router.post(
        "/refund-operations/{operation_id}/retry",
        response_model=RefundView,
        responses={202: {"model": RefundView}},
    )
    def retry(
        operation_id: UUID,
        payload: RefundCommand,
        response: Response,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
        client: Annotated[MockProviderClient, Depends(provider)],
    ) -> RefundView | JSONResponse:
        """Lookup first; only confirmed missing plus fresh authorization permits same-key retry."""
        return _response(retry_refund(db, caller, operation_id, payload, client), response)

    @router.post(
        "/refund-operations/{operation_id}/sync-ticket",
        response_model=TicketView,
        responses={202: {"model": TicketView}},
    )
    def complete_ticket(
        operation_id: UUID,
        response: Response,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
        client: Annotated[MockProviderClient, Depends(provider)],
    ) -> TicketView:
        result = sync_refund_ticket(db, caller, operation_id, client)
        response.headers["Cache-Control"] = "no-store"
        response.status_code = 200 if result.provider_sync_status.value == "succeeded" else 202
        return result

    return router
