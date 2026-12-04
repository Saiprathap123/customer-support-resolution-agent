import asyncio
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Body, Depends, Request, Security
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.agents.contracts import AnalysisResult
from app.agents.workflow import run_analysis
from app.api.dependencies import IdentityDependency, SessionDependency
from app.auth.access import resolve_access
from app.auth.tokens import Identity
from app.config import Settings
from app.harness.gateway import GroqGateway
from app.harness.runtime import AgentConfig, AgentHarness
from app.observability.context import workflow_trace
from app.observability.langfuse import AgentTrace
from app.providers.client import MockProviderClient
from app.schemas.agent_proposals import AgentProposalEvidence, AgentProposalView
from app.schemas.assessments import AssessmentRequest
from app.schemas.common import ErrorResponse
from app.schemas.eligibility import Evidence
from app.services.agent_handoff import HandoffConflict, create_agent_proposal, get_agent_evidence
from app.services.agent_runs import AgentRunView, execute_run, inspect_run, resume_run
from app.services.tickets import get_ticket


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
        runtime = AgentHarness(
            analysis_config(),
            caller,
            lambda: Session(request.app.state.engine),
            provider_factory=lambda: MockProviderClient(
                base_url=settings.mock_provider_base_url,
                timeout_seconds=settings.mock_provider_timeout_seconds,
            ),
        )
        runtime.trace_factory = lambda context: AgentTrace(settings, context)
        runtime.model_fingerprint = {
            "model": settings.groq_model,
            "input_rate": settings.groq_input_cost_microusd_per_million,
            "output_rate": settings.groq_output_cost_microusd_per_million,
        }
        return runtime

    @router.post("/tickets/{ticket_id}/agent-runs", response_model=AgentRunView)
    async def start_run(
        ticket_id: UUID,
        request: Request,
        caller: Annotated[Identity, Security(identity)],
        payload: AssessmentRequest,
    ):
        if not settings.agent_enabled:
            return disabled()
        result = await execute_run(harness(request, caller), ticket_id, payload.request_id, gateway)
        return JSONResponse(
            content=result.model_dump(mode="json"), headers={"Cache-Control": "no-store"}
        )

    @router.get("/agent-runs/{run_id}", response_model=AgentRunView)
    def read_run(run_id: UUID, request: Request, caller: Annotated[Identity, Security(identity)]):
        result = inspect_run(harness(request, caller), run_id)
        return JSONResponse(
            content=result.model_dump(mode="json"), headers={"Cache-Control": "no-store"}
        )

    @router.post("/agent-runs/{run_id}/resume", response_model=AgentRunView)
    async def resume(
        run_id: UUID,
        request: Request,
        caller: Annotated[Identity, Security(identity)],
        payload: Annotated[AnalysisRequest | None, Body()] = None,
    ):
        if not settings.agent_enabled:
            return disabled()
        result = await resume_run(harness(request, caller), run_id, gateway)
        return JSONResponse(
            content=result.model_dump(mode="json"), headers={"Cache-Control": "no-store"}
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

        async def durable(runtime, ticket_id, factory):
            saved = await execute_run(runtime, ticket_id, payload.request_id, factory)
            if saved.result is None:
                raise HandoffConflict(saved.reason_code or "AGENT_RUN_INCOMPLETE")
            return saved.result

        result = await create_agent_proposal(
            harness(request, caller), ticket_id, payload, gateway, analysis_runner=durable
        )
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
        runtime = harness(request, caller)

        def context():
            with runtime.session_factory() as db:
                access = resolve_access(db, caller)
                get_ticket(db, caller, ticket_id)
                return workflow_trace(uuid4(), access.tenant_id, ticket_id)

        runtime.trace = AgentTrace(settings, await asyncio.to_thread(context))
        try:
            with runtime.trace.span("analysis.advisory", "span"):
                result = await run_analysis(runtime, ticket_id, gateway)
                runtime.trace.outcome(result.reason_code, result.status)
        finally:
            await runtime.trace.export()
        return JSONResponse(
            content=result.model_dump(mode="json"), headers={"Cache-Control": "no-store"}
        )

    return router
