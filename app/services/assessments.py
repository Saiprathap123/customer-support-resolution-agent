"""Assessments are provisional evidence, never approval, reservation or execution."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid5

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.access import AccessDenied, resolve_access
from app.auth.tokens import Identity
from app.db.models import (
    AccessRole,
    ActionProposal,
    AuditEvent,
    Order,
    RunStatus,
    Ticket,
    WorkflowRun,
)
from app.observability.context import workflow_trace
from app.schemas.agent_proposals import AgentProposalEvidence
from app.schemas.assessments import (
    AssessmentOutput,
    AssessmentRequest,
    AssessmentView,
    ProposalPayload,
    ProposalView,
)
from app.schemas.eligibility import EligibilityResult, Outcome, RefundFacts
from app.services.eligibility import EXECUTION_CAP_MINOR, RULESET, evaluate_refund
from app.services.refund_facts import digest, load_refund_facts
from app.services.tickets import TicketNotFound, scoped_tickets

RUN_NAMESPACE = UUID("8c571431-1d22-40f9-b89e-282b1e40b284")


class AssessmentNotFound(Exception):
    pass


class ProposalNotFound(Exception):
    pass


class AssessmentFormatError(Exception):
    pass


@dataclass(frozen=True)
class AssessmentResult:
    created: bool
    view: AssessmentView


def validated_proposal(row: ActionProposal) -> ProposalPayload:
    try:
        payload = ProposalPayload.model_validate(row.payload)
        evidence = payload.evidence
        check = evaluate_refund(evidence, now=payload.assessed_at)
        if (
            digest(row.payload) != row.payload_hash
            or digest(evidence.model_dump(mode="json")) != payload.evidence_hash
            or payload.tenant_id != row.tenant_id
            or evidence.tenant_id != row.tenant_id
            or payload.order_id != row.order_id
            or evidence.order_id != row.order_id
            or payload.customer_id != evidence.customer_id
            or payload.amount_minor != row.amount_minor
            or payload.currency != row.currency
            or payload.policy_document_id != row.policy_document_id
            or check.outcome != Outcome.ELIGIBLE
            or check.amount_minor != row.amount_minor
            or check.policy_document_id != row.policy_document_id
        ):
            raise AssessmentFormatError()
        return payload
    except (ValidationError, TypeError, ValueError, KeyError):
        raise AssessmentFormatError() from None


def proposal_view(row: ActionProposal) -> ProposalView:
    payload = validated_proposal(row)
    return ProposalView(
        id=row.id,
        run_id=row.run_id,
        order_id=row.order_id,
        amount_minor=row.amount_minor,
        currency=row.currency,
        policy_document_id=row.policy_document_id,
        policy_version=payload.policy_version,
        payload_hash=row.payload_hash,
        evidence_hash=payload.evidence_hash,
        status=row.status,
        created_at=row.created_at,
    )


def _view(db: Session, run: WorkflowRun) -> AssessmentView:
    try:
        output = AssessmentOutput.model_validate(run.output)
        proposal = db.scalar(
            select(ActionProposal)
            .execution_options(populate_existing=True)
            .where(ActionProposal.tenant_id == run.tenant_id, ActionProposal.run_id == run.id)
        )
        return AssessmentView(
            id=run.id,
            ticket_id=run.ticket_id,
            order_id=run.order_id,
            status=run.status,
            assessed_at=run.started_at,
            result=output.eligibility,
            proposal=proposal_view(proposal) if proposal else None,
            langfuse_trace_id=run.langfuse_trace_id,
        )
    except (ValidationError, TypeError, ValueError):
        raise AssessmentFormatError() from None


def preview_eligibility(
    db: Session, identity: Identity, ticket_id: UUID, *, now: datetime
) -> EligibilityResult:
    return evaluate_refund(read_eligibility_facts(db, identity, ticket_id), now=now)


def read_eligibility_facts(db: Session, identity: Identity, ticket_id: UUID) -> RefundFacts:
    """Return authorized financial evidence; callers own transaction isolation."""
    access = resolve_access(db, identity)
    ticket = db.scalar(scoped_tickets(access).where(Ticket.id == ticket_id))
    if ticket is None:
        raise TicketNotFound()
    order = db.scalar(
        select(Order)
        .where(Order.tenant_id == access.tenant_id, Order.id == ticket.order_id)
        .execution_options(populate_existing=True)
    )
    if order is None:
        raise TicketNotFound()
    return load_refund_facts(db, ticket, order)


def assessment_run_id(tenant_id: UUID, ticket_id: UUID, request_id: UUID) -> UUID:
    return uuid5(RUN_NAMESPACE, f"{tenant_id}:{ticket_id}:{request_id}")


def assess_ticket(
    db: Session,
    identity: Identity,
    ticket_id: UUID,
    request: AssessmentRequest,
    *,
    now: datetime,
    agent_evidence: AgentProposalEvidence | None = None,
) -> AssessmentResult:
    access = resolve_access(db, identity)
    if access.role not in (AccessRole.CUSTOMER, AccessRole.SUPPORT):
        raise AccessDenied()
    ticket = db.scalar(scoped_tickets(access).where(Ticket.id == ticket_id))
    if ticket is None:
        raise TicketNotFound()
    order = db.scalar(
        select(Order)
        .where(Order.tenant_id == access.tenant_id, Order.id == ticket.order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    ticket = (
        db.scalar(
            scoped_tickets(access)
            .where(Ticket.id == ticket_id, Ticket.order_id == order.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if order
        else None
    )
    if ticket is None:
        raise TicketNotFound()
    run_id = assessment_run_id(access.tenant_id, ticket.id, request.request_id)
    existing = db.scalar(
        select(WorkflowRun)
        .execution_options(populate_existing=True)
        .where(
            WorkflowRun.tenant_id == access.tenant_id,
            WorkflowRun.id == run_id,
            WorkflowRun.ticket_id == ticket.id,
            WorkflowRun.order_id == order.id,
        )
    )
    if existing is not None:
        return AssessmentResult(created=False, view=_view(db, existing))
    facts = load_refund_facts(db, ticket, order)
    result = evaluate_refund(facts, now=now)
    status = {
        Outcome.ELIGIBLE: RunStatus.AWAITING_APPROVAL,
        Outcome.AWAITING_INFORMATION: RunStatus.AWAITING_INFORMATION,
        Outcome.ESCALATED: RunStatus.ESCALATED,
    }.get(result.outcome, RunStatus.COMPLETED)
    evidence_hash = digest(facts.model_dump(mode="json"))
    run = WorkflowRun(
        id=run_id,
        tenant_id=access.tenant_id,
        ticket_id=ticket.id,
        order_id=order.id,
        langfuse_trace_id=(agent_evidence.langfuse_trace_id if agent_evidence else None)
        or workflow_trace(run_id, access.tenant_id, ticket.id).trace_id,
        status=status,
        started_at=now,
        completed_at=now if status == RunStatus.COMPLETED else None,
        config_snapshot={
            "engine": RULESET,
            "request_id": str(request.request_id),
            "facts": facts.model_dump(mode="json"),
            "facts_hash": evidence_hash,
            "execution_cap_minor": EXECUTION_CAP_MINOR,
            **(
                {"agent_evidence": agent_evidence.model_dump(mode="json")} if agent_evidence else {}
            ),
        },
        output=AssessmentOutput(schema_version=1, eligibility=result).model_dump(mode="json"),
    )
    db.add(run)
    db.flush()
    if result.outcome == Outcome.ELIGIBLE:
        payload = ProposalPayload(
            schema_version=1,
            action_type="refund",
            tenant_id=access.tenant_id,
            customer_id=ticket.customer_id,
            order_id=order.id,
            amount_minor=result.amount_minor,
            currency=result.currency,
            policy_document_id=result.policy_document_id,
            policy_version=result.policy_version,
            ruleset=RULESET,
            assessed_at=now,
            evidence=facts,
            evidence_hash=evidence_hash,
        )
        db.add(
            ActionProposal(
                tenant_id=access.tenant_id,
                run_id=run.id,
                order_id=order.id,
                amount_minor=payload.amount_minor,
                currency=payload.currency,
                policy_document_id=payload.policy_document_id,
                payload=payload.model_dump(mode="json"),
                payload_hash=digest(payload.model_dump(mode="json")),
            )
        )
        db.flush()
    db.add(
        AuditEvent(
            tenant_id=access.tenant_id,
            run_id=run.id,
            actor=f"binding:{access.binding_id}",
            event_type="refund_assessed",
            redacted_payload={
                "outcome": result.outcome.value,
                "reason_code": result.reason_code.value,
                "evidence_hash": evidence_hash,
            },
        )
    )
    db.flush()
    return AssessmentResult(created=True, view=_view(db, run))


def get_assessment(db: Session, identity: Identity, run_id: UUID) -> AssessmentView:
    access = resolve_access(db, identity)
    run = db.scalar(
        select(WorkflowRun)
        .execution_options(populate_existing=True)
        .where(
            WorkflowRun.tenant_id == access.tenant_id,
            WorkflowRun.id == run_id,
            WorkflowRun.ticket_id.in_(scoped_tickets(access).with_only_columns(Ticket.id)),
        )
    )
    if run is None:
        raise AssessmentNotFound()
    return _view(db, run)


def get_proposal(db: Session, identity: Identity, proposal_id: UUID) -> ProposalView:
    access = resolve_access(db, identity)
    permitted_runs = select(WorkflowRun.id).where(
        WorkflowRun.tenant_id == access.tenant_id,
        WorkflowRun.ticket_id.in_(scoped_tickets(access).with_only_columns(Ticket.id)),
    )
    row = db.scalar(
        select(ActionProposal)
        .execution_options(populate_existing=True)
        .where(
            ActionProposal.tenant_id == access.tenant_id,
            ActionProposal.id == proposal_id,
            ActionProposal.run_id.in_(permitted_runs),
        )
    )
    if row is None:
        raise ProposalNotFound()
    return proposal_view(row)
