"""Explicit server-side analysis to deterministic proposal handoff; no payment calls."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID, uuid5

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.agents.contracts import AnalysisResult
from app.agents.workflow import material, run_analysis
from app.auth.access import AccessContext, AccessDenied, resolve_access
from app.auth.tokens import Identity
from app.db.models import AccessRole, AuditEvent, PolicyChunk, PolicyDocument, Ticket, WorkflowRun
from app.harness.gateway import GroqGateway
from app.harness.runtime import AgentHarness
from app.schemas.agent_proposals import AgentProposalEvidence, AgentProposalView
from app.schemas.assessments import AssessmentRequest, ProposalView
from app.schemas.policies import PolicyReference
from app.services.approvals import lock_actor
from app.services.assessments import assess_ticket, assessment_run_id, get_assessment, get_proposal
from app.services.investigation import read_case_snapshot
from app.services.refund_facts import digest
from app.services.tickets import TicketNotFound, scoped_tickets

NAMESPACE = UUID("45df7b57-b40d-4d6e-a1a5-f021ea4926b3")


class HandoffConflict(Exception):
    def __init__(self, code: str, *, retryable: bool = False):
        self.code, self.retryable = code, retryable
        super().__init__(code)


@dataclass(frozen=True)
class HandoffResult:
    created: bool
    view: AgentProposalView


def _evidence_hash(evidence: AgentProposalEvidence) -> str:
    payload = evidence.model_dump(mode="json")
    # Preserve seals created before optional trace linkage was introduced.
    if payload["langfuse_trace_id"] is None:
        payload.pop("langfuse_trace_id")
    return digest(payload)


def _scope(db: Session, identity: Identity, ticket_id: UUID) -> tuple[AccessContext, Ticket]:
    access = resolve_access(db, identity)
    if access.role not in (AccessRole.CUSTOMER, AccessRole.SUPPORT):
        raise AccessDenied()
    ticket = db.scalar(scoped_tickets(access).where(Ticket.id == ticket_id))
    if ticket is None:
        raise TicketNotFound()
    return access, ticket


def _request(access: AccessContext, ticket_id: UUID, request_id: UUID) -> AssessmentRequest:
    return AssessmentRequest(
        request_id=uuid5(
            NAMESPACE, f"{access.tenant_id}:{access.binding_id}:{ticket_id}:{request_id}"
        )
    )


def get_agent_evidence(db: Session, identity: Identity, proposal_id: UUID) -> AgentProposalEvidence:
    proposal = get_proposal(db, identity, proposal_id)
    access = resolve_access(db, identity)
    run = db.scalar(
        select(WorkflowRun)
        .where(WorkflowRun.id == proposal.run_id, WorkflowRun.tenant_id == access.tenant_id)
        .execution_options(populate_existing=True)
    )
    if run is None:
        raise HandoffConflict("AGENT_EVIDENCE_UNAVAILABLE")
    events = db.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.tenant_id == access.tenant_id,
            AuditEvent.run_id == run.id,
            AuditEvent.event_type == "agent_proposal_handoff",
        )
        .limit(2)
    ).all()
    try:
        evidence = AgentProposalEvidence.model_validate(run.config_snapshot["agent_evidence"])
        if len(events) != 1:
            raise ValueError("Missing or ambiguous seal")
        event = events[0]
        if (
            evidence.ticket_id != run.ticket_id
            or evidence.financial_facts_hash != run.config_snapshot["facts_hash"]
            or event.actor != f"binding:{evidence.initiating_binding_id}"
            or event.redacted_payload
            != {
                "request_id": str(evidence.request_id),
                "analysis_id": str(evidence.analysis_id),
                "proposal_id": str(proposal.id),
                "proposal_payload_hash": proposal.payload_hash,
                "agent_evidence_hash": _evidence_hash(evidence),
            }
        ):
            raise ValueError("Invalid source seal")
    except (ValueError, KeyError, TypeError, ValidationError):
        raise HandoffConflict("AGENT_EVIDENCE_INVALID") from None
    return evidence


def _existing(
    db: Session, identity: Identity, ticket_id: UUID, request: AssessmentRequest
) -> HandoffResult | None:
    access, _ = _scope(db, identity, ticket_id)
    derived = _request(access, ticket_id, request.request_id)
    run_id = assessment_run_id(access.tenant_id, ticket_id, derived.request_id)
    run = db.scalar(
        select(WorkflowRun).where(
            WorkflowRun.tenant_id == access.tenant_id, WorkflowRun.id == run_id
        )
    )
    if run is None:
        return None
    view = get_assessment(db, identity, run.id)
    if view.proposal is None:
        raise HandoffConflict("HANDOFF_KEY_CONFLICT")
    evidence = get_agent_evidence(db, identity, view.proposal.id)
    if (
        evidence.request_id != request.request_id
        or evidence.initiating_binding_id != access.binding_id
    ):
        raise HandoffConflict("HANDOFF_KEY_CONFLICT")
    return HandoffResult(
        False,
        AgentProposalView(
            request_id=request.request_id,
            reason_code="PROPOSAL_REQUIRES_APPROVAL",
            assessment=view,
            evidence=evidence,
        ),
    )


def _preflight(
    harness: AgentHarness, ticket_id: UUID, request: AssessmentRequest
) -> HandoffResult | None:
    with harness.session_factory() as db:
        return _existing(db, harness.identity, ticket_id, request)


def _verify_citations(
    db: Session, tenant_id: UUID, proposal: ProposalView, analysis: AnalysisResult
) -> None:
    refs = analysis.citations
    if len(refs) != 3 or {p.section_reference for p in refs} != {
        "section_1",
        "section_2",
        "section_3",
    }:
        raise HandoffConflict("HANDOFF_CITATIONS_INVALID")
    for cited in refs:
        row = db.execute(
            select(PolicyDocument, PolicyChunk)
            .join(
                PolicyChunk,
                (PolicyChunk.tenant_id == PolicyDocument.tenant_id)
                & (PolicyChunk.document_id == PolicyDocument.id),
            )
            .where(
                PolicyDocument.tenant_id == tenant_id,
                PolicyDocument.id == proposal.policy_document_id,
                PolicyChunk.id == cited.chunk_id,
            )
        ).one_or_none()
        if row is None:
            raise HandoffConflict("HANDOFF_EVIDENCE_CHANGED", retryable=True)
        doc, chunk = row
        reference = PolicyReference(
            document_id=doc.id,
            chunk_id=chunk.id,
            policy_name=doc.name,
            version=doc.version,
            section_reference=chunk.section_reference,
            source_uri=doc.source_uri,
            effective_from=doc.effective_from,
            effective_to=doc.effective_to,
            content_sha256=sha256(chunk.content.encode()).hexdigest(),
        )
        expected = "pol_" + digest(
            {"tenant_id": str(tenant_id), **reference.model_dump(mode="json")}
        )
        if (
            cited.citation_id != expected
            or cited.content != chunk.content
            or PolicyReference.model_validate(
                cited.model_dump(include=PolicyReference.model_fields.keys())
            )
            != reference
        ):
            raise HandoffConflict("HANDOFF_EVIDENCE_CHANGED", retryable=True)


def _persist(
    harness: AgentHarness, ticket_id: UUID, request: AssessmentRequest, analysis: AnalysisResult
) -> HandoffResult:
    try:
        with harness.session_factory() as db:
            db.connection(execution_options={"isolation_level": "SERIALIZABLE"})
            replay = _existing(db, harness.identity, ticket_id, request)
            if replay is not None:
                return replay
            access, _ = _scope(db, harness.identity, ticket_id)
            now = datetime.now(UTC)
            _, current = read_case_snapshot(db, harness.identity, ticket_id, now=now)
            if (
                analysis.ticket_id != ticket_id
                or analysis.investigation is None
                or analysis.financial_facts_hash is None
                or material(current) != material(analysis.investigation.facts)
            ):
                raise HandoffConflict("HANDOFF_EVIDENCE_CHANGED", retryable=True)
            evidence = AgentProposalEvidence(
                request_id=request.request_id,
                ticket_id=ticket_id,
                initiating_binding_id=access.binding_id,
                analysis_id=analysis.analysis_id,
                langfuse_trace_id=analysis.langfuse_trace_id,
                workflow_version=analysis.workflow_version,
                validated_at=now,
                financial_facts_hash=analysis.financial_facts_hash,
                case_facts_hash=material(current),
                citations=analysis.citations,
                generations=analysis.generations,
                budget=analysis.budget,
            )
            assessment = assess_ticket(
                db,
                harness.identity,
                ticket_id,
                _request(access, ticket_id, request.request_id),
                now=now,
                agent_evidence=evidence,
            )
            if not assessment.created:
                replay = _existing(db, harness.identity, ticket_id, request)
                if replay is None:
                    raise HandoffConflict("HANDOFF_KEY_CONFLICT")
                return replay
            proposal = assessment.view.proposal
            run = db.get(WorkflowRun, assessment.view.id)
            if (
                proposal is None
                or assessment.view.result != analysis.eligibility
                or run.config_snapshot["facts_hash"] != analysis.financial_facts_hash
            ):
                raise HandoffConflict("HANDOFF_EVIDENCE_CHANGED", retryable=True)
            _verify_citations(db, access.tenant_id, proposal, analysis)
            lock_actor(db, access)
            db.add(
                AuditEvent(
                    tenant_id=access.tenant_id,
                    run_id=run.id,
                    actor=f"binding:{access.binding_id}",
                    event_type="agent_proposal_handoff",
                    redacted_payload={
                        "request_id": str(request.request_id),
                        "analysis_id": str(analysis.analysis_id),
                        "proposal_id": str(proposal.id),
                        "proposal_payload_hash": proposal.payload_hash,
                        "agent_evidence_hash": _evidence_hash(evidence),
                    },
                )
            )
            db.commit()
            return HandoffResult(
                True,
                AgentProposalView(
                    request_id=request.request_id,
                    reason_code="PROPOSAL_REQUIRES_APPROVAL",
                    assessment=assessment.view,
                    evidence=evidence,
                ),
            )
    except DBAPIError as exc:
        state = getattr(exc.orig, "sqlstate", None)
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if state in ("40001", "40P01") or (state == "23505" and constraint == "pk_workflow_runs"):
            raise HandoffConflict("HANDOFF_RETRY", retryable=True) from None
        raise


async def create_agent_proposal(
    harness: AgentHarness,
    ticket_id: UUID,
    request: AssessmentRequest,
    gateway_factory: Callable[[], GroqGateway],
    *,
    analysis_runner=None,
) -> HandoffResult:
    replay = await asyncio.to_thread(_preflight, harness, ticket_id, request)
    if replay is not None:
        return replay
    analysis = await (analysis_runner or run_analysis)(harness, ticket_id, gateway_factory)
    replay = await asyncio.to_thread(_preflight, harness, ticket_id, request)
    if replay is not None:
        return replay
    if analysis.status != "recommendation" or analysis.recommendation != "request_approval":
        return HandoffResult(
            False,
            AgentProposalView(
                request_id=request.request_id,
                reason_code=analysis.reason_code,
                assessment=None,
                evidence=None,
            ),
        )
    return await asyncio.to_thread(_persist, harness, ticket_id, request, analysis)
