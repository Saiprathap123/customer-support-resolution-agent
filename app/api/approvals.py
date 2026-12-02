from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, Security
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.dependencies import IdentityDependency, SessionDependency
from app.auth.tokens import Identity
from app.schemas.approvals import (
    ApprovalCheck,
    ApprovalPage,
    ApprovalQuery,
    ApprovalRequest,
    ApprovalView,
    ReviewerDecision,
)
from app.schemas.common import ErrorResponse
from app.services.approvals import (
    ApprovalOutcome,
    check_approval,
    decide_approval,
    get_approval,
    list_approvals,
    request_approval,
)


def _response(result: ApprovalOutcome, response: Response) -> ApprovalView | JSONResponse:
    # Called AFTER the transaction commits: a 409 must retain expiry/invalidation evidence.
    if result.error:
        return JSONResponse(
            status_code=409,
            content=ErrorResponse(
                error_code=result.error.value,
                retryable=False,
                message="Approval cannot be used; inspect the proposal and approval state",
            ).model_dump(),
            headers={"Cache-Control": "no-store"},
        )
    if result.approval is None:
        raise RuntimeError("Successful approval command requires a result")
    response.headers["Cache-Control"] = "no-store"
    response.headers["Location"] = f"/approvals/{result.approval.id}"
    return result.approval


def approval_router(identity: IdentityDependency, session: SessionDependency) -> APIRouter:
    router = APIRouter(
        tags=["Human approvals"],
        responses={code: {"model": ErrorResponse} for code in (400, 401, 403, 404, 409, 422, 503)},
    )

    @router.post(
        "/proposals/{proposal_id}/approval-requests",
        response_model=ApprovalView,
        status_code=201,
        responses={200: {"model": ApprovalView}},
    )
    def create(
        proposal_id: UUID,
        payload: ApprovalRequest,
        response: Response,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
    ) -> ApprovalView | JSONResponse:
        """Request review of an exact proposal; replay never extends its 24-hour deadline."""
        with db.begin():
            result = request_approval(db, caller, proposal_id, payload)
        response.status_code = 201 if result.created else 200
        return _response(result, response)

    @router.get("/approvals", response_model=ApprovalPage)
    def queue(
        query: Annotated[ApprovalQuery, Query()],
        response: Response,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
    ) -> ApprovalPage:
        """Reviewer queue; recorded states do not authorize financial execution."""
        response.headers["Cache-Control"] = "no-store"
        return list_approvals(db, caller, query)

    @router.get("/approvals/{approval_id}", response_model=ApprovalView)
    def inspect(
        approval_id: UUID,
        response: Response,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
    ) -> ApprovalView:
        response.headers["Cache-Control"] = "no-store"
        return get_approval(db, caller, approval_id)

    @router.post("/approvals/{approval_id}/decision", response_model=ApprovalView)
    def decide(
        approval_id: UUID,
        payload: ReviewerDecision,
        response: Response,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
    ) -> ApprovalView | JSONResponse:
        """Record an independent reviewer's immutable decision; no funds move."""
        with db.begin():
            result = decide_approval(db, caller, approval_id, payload)
        return _response(result, response)

    @router.get("/approvals/{approval_id}/validation", response_model=ApprovalCheck)
    def validate(
        approval_id: UUID,
        response: Response,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
    ) -> ApprovalCheck:
        """Check current usability. Future execution must revalidate in its own transaction."""
        response.headers["Cache-Control"] = "no-store"
        return check_approval(db, caller, approval_id)

    return router
