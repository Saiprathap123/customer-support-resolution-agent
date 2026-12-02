from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, Security
from sqlalchemy.orm import Session

from app.api.dependencies import IdentityDependency, SessionDependency
from app.auth.tokens import Identity
from app.schemas.assessments import AssessmentRequest, AssessmentView, ProposalView
from app.schemas.common import ErrorResponse
from app.schemas.eligibility import EligibilityResult
from app.services.assessments import (
    assess_ticket,
    get_assessment,
    get_proposal,
    preview_eligibility,
)


def assessment_router(identity: IdentityDependency, session: SessionDependency) -> APIRouter:
    router = APIRouter(
        tags=["Deterministic resolution"],
        responses={code: {"model": ErrorResponse} for code in (400, 401, 403, 404, 409, 422, 503)},
    )

    @router.get("/tickets/{ticket_id}/eligibility", response_model=EligibilityResult)
    def preview(
        ticket_id: UUID,
        response: Response,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
    ) -> EligibilityResult:
        """Inspect current recorded facts; this does not approve or reserve money."""
        response.headers["Cache-Control"] = "no-store"
        return preview_eligibility(db, caller, ticket_id, now=datetime.now(UTC))

    @router.post(
        "/tickets/{ticket_id}/assessments",
        response_model=AssessmentView,
        status_code=201,
        responses={200: {"model": AssessmentView}},
    )
    def create(
        ticket_id: UUID,
        payload: AssessmentRequest,
        response: Response,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
    ) -> AssessmentView:
        """Persist an assessment/proposal. Reuse request_id for replay; no financial execution."""
        with db.begin():
            result = assess_ticket(db, caller, ticket_id, payload, now=datetime.now(UTC))
        response.status_code = 201 if result.created else 200
        response.headers["Cache-Control"] = "no-store"
        response.headers["Location"] = f"/workflow-runs/{result.view.id}"
        return result.view

    @router.get("/workflow-runs/{run_id}", response_model=AssessmentView)
    def inspect_run(
        run_id: UUID,
        response: Response,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
    ) -> AssessmentView:
        response.headers["Cache-Control"] = "no-store"
        return get_assessment(db, caller, run_id)

    @router.get("/proposals/{proposal_id}", response_model=ProposalView)
    def inspect_proposal(
        proposal_id: UUID,
        response: Response,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
    ) -> ProposalView:
        response.headers["Cache-Control"] = "no-store"
        return get_proposal(db, caller, proposal_id)

    return router
