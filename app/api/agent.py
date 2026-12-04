from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Request, Security
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.agents.contracts import AnalysisResult
from app.agents.workflow import run_analysis
from app.api.dependencies import IdentityDependency, SessionDependency
from app.auth.tokens import Identity
from app.config import Settings
from app.harness.gateway import GroqGateway
from app.harness.runtime import AgentConfig, AgentHarness
from app.providers.client import MockProviderClient
from app.schemas.agent_proposals import AgentProposalEvidence, AgentProposalView
from app.schemas.assessments import AssessmentRequest
from app.schemas.common import ErrorResponse
from app.schemas.eligibility import Evidence
from app.services.agent_handoff import create_agent_proposal, get_agent_evidence


class AnalysisRequest(Evidence):
    """No caller-owned authority, model or budget configuration."""


def analysis_config() -> AgentConfig:
    return AgentConfig(
        allowed_tools=frozenset(
            ("investigate_ticket", "search_policy", "preview_refund_eligibility")
        ),
        max_steps=24,
        max_model_calls=4,
        max_tokens=60000,
        max_cost_microusd=20000,
        timeout_seconds=60,
    )


def agent_router(
    settings: Settings, identity: IdentityDependency, session: SessionDependency
) -> APIRouter:
    router = APIRouter(
        tags=["AI analysis"],
        responses={code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 503)},
    )

    def disabled() -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content=ErrorResponse(
                error_code="AGENT_DISABLED", retryable=False, message="AI analysis is not enabled"
            ).model_dump(),
            headers={"Cache-Control": "no-store"},
        )

    def gateway() -> GroqGateway:
        return GroqGateway(
            api_key=settings.groq_api_key,
            model=settings.groq_model,
            timeout_seconds=settings.groq_timeout_seconds,
            input_cost_microusd_per_million=settings.groq_input_cost_microusd_per_million,
            output_cost_microusd_per_million=settings.groq_output_cost_microusd_per_million,
        )

    def harness(request: Request, caller: Identity) -> AgentHarness:
        return AgentHarness(
            analysis_config(),
            caller,
            lambda: Session(request.app.state.engine),
            provider_factory=lambda: MockProviderClient(
                base_url=settings.mock_provider_base_url,
                timeout_seconds=settings.mock_provider_timeout_seconds,
            ),
        )

    @router.post(
        "/tickets/{ticket_id}/agent-proposals",
        response_model=AgentProposalView,
        responses={201: {"model": AgentProposalView}},
    )
    async def propose(
        ticket_id: UUID,
        request: Request,
        caller: Annotated[Identity, Security(identity)],
        payload: AssessmentRequest,
    ) -> JSONResponse:
        """Run analysis and deterministically create a proposal requiring separate approval."""
        if not settings.agent_enabled:
            return disabled()
        result = await create_agent_proposal(harness(request, caller), ticket_id, payload, gateway)
        headers = {"Cache-Control": "no-store"}
        if result.view.assessment:
            headers["Location"] = f"/workflow-runs/{result.view.assessment.id}"
        return JSONResponse(
            status_code=201 if result.created else 200,
            content=result.view.model_dump(mode="json"),
            headers=headers,
        )

    @router.get("/proposals/{proposal_id}/agent-evidence", response_model=AgentProposalEvidence)
    def evidence(
        proposal_id: UUID,
        caller: Annotated[Identity, Security(identity)],
        db: Annotated[Session, Depends(session)],
    ) -> JSONResponse:
        """Read sealed historical source evidence using current business permissions."""
        result = get_agent_evidence(db, caller, proposal_id)
        return JSONResponse(
            content=result.model_dump(mode="json"), headers={"Cache-Control": "no-store"}
        )

    @router.post("/tickets/{ticket_id}/agent-analysis", response_model=AnalysisResult)
    async def analyze(
        ticket_id: UUID,
        request: Request,
        caller: Annotated[Identity, Security(identity)],
        payload: Annotated[AnalysisRequest | None, Body()] = None,
    ) -> AnalysisResult | JSONResponse:
        """Run bounded advisory analysis. This neither creates nor executes a financial proposal."""
        if not settings.agent_enabled:
            return disabled()
        result = await run_analysis(harness(request, caller), ticket_id, gateway)
        return JSONResponse(
            content=result.model_dump(mode="json"), headers={"Cache-Control": "no-store"}
        )

    return router
