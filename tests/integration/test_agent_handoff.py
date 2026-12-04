import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import ActionProposal, Approval, AuditEvent, RefundOperation, WorkflowRun
from app.schemas.assessments import AssessmentRequest
from app.services.agent_handoff import HandoffConflict, create_agent_proposal, get_agent_evidence
from tests.integration.test_agent_analysis import runner

pytestmark = pytest.mark.postgres


def test_handoff_creates_one_pending_proposal_and_replays_without_model(committed_assessment_case):
    case = committed_assessment_case
    request = AssessmentRequest(request_id=uuid4())
    harness, factory, calls = runner(case)
    first = asyncio.run(create_agent_proposal(harness, case.ticket_id, request, factory))
    assert first.created and first.view.assessment.proposal.status == "pending"
    assert (
        len(first.view.evidence.citations) == 3
        and first.view.assessment.proposal.amount_minor == 249900
    )
    assert len(calls) == 4
    harness2, factory2, calls2 = runner(case)
    replay = asyncio.run(create_agent_proposal(harness2, case.ticket_id, request, factory2))
    assert not replay.created and replay.view == first.view and not calls2
    with Session(case.engine) as db:
        assert db.scalar(select(func.count()).select_from(ActionProposal)) == 1
        assert db.scalar(select(func.count()).select_from(WorkflowRun)) == 1
        assert db.scalar(select(func.count()).select_from(Approval)) == 0
        assert db.scalar(select(func.count()).select_from(RefundOperation)) == 0
        assert (
            db.scalar(
                select(func.count())
                .select_from(AuditEvent)
                .where(AuditEvent.event_type == "agent_proposal_handoff")
            )
            == 1
        )
        evidence = get_agent_evidence(db, case.identity, first.view.assessment.proposal.id)
        assert evidence == first.view.evidence

    # Source seals written before optional tracing fields must remain readable.
    with Session(case.engine) as db, db.begin():
        row = db.get(WorkflowRun, first.view.assessment.id)
        snapshot = dict(row.config_snapshot)
        source = dict(snapshot["agent_evidence"])
        source.pop("langfuse_trace_id")
        snapshot["agent_evidence"] = source
        row.config_snapshot = snapshot
    with Session(case.engine) as db:
        assert get_agent_evidence(db, case.identity, first.view.assessment.proposal.id) == evidence


@pytest.mark.parametrize("mode", ["forged", "timeout"])
def test_blocked_analysis_creates_no_financial_records(committed_assessment_case, mode):
    case = committed_assessment_case
    harness, factory, _ = runner(case, mode)
    result = asyncio.run(
        create_agent_proposal(
            harness, case.ticket_id, AssessmentRequest(request_id=uuid4()), factory
        )
    )
    assert not result.created and result.view.assessment is None and result.view.evidence is None
    with Session(case.engine) as db:
        for model in (WorkflowRun, ActionProposal, AuditEvent):
            assert db.scalar(select(func.count()).select_from(model)) == 0


@pytest.mark.parametrize(
    "change", ["case", "policy", "payment_reference", "citation_metadata", "revocation"]
)
def test_change_after_analysis_rolls_back_entire_handoff(
    committed_assessment_case, monkeypatch, change
):
    from app.auth.access import AccessDenied
    from app.db.demo_data import demo_id
    from app.db.models import AccessBinding, Order, Payment, PolicyChunk
    from app.services import agent_handoff

    case = committed_assessment_case
    original = agent_handoff.run_analysis

    async def changed(*args):
        result = await original(*args)
        assert result.recommendation == "request_approval"
        if change == "citation_metadata":
            citation = result.citations[0].model_copy(update={"source_uri": "internal://forged"})
            return result.model_copy(update={"citations": (citation, *result.citations[1:])})
        with Session(case.engine) as db, db.begin():
            if change == "case":
                db.get(Order, demo_id("orders", "eligible_refund")).paid_amount_minor += 1
            elif change == "policy":
                db.get(PolicyChunk, demo_id("policy_chunks", "refund:3")).content += " Changed."
            elif change == "payment_reference":
                db.scalar(
                    select(Payment).where(Payment.order_id == demo_id("orders", "eligible_refund"))
                ).provider_reference = "replacement-payment-reference"
            else:
                db.scalar(
                    select(AccessBinding).where(AccessBinding.subject == case.identity.subject)
                ).enabled = False
        return result

    monkeypatch.setattr(agent_handoff, "run_analysis", changed)
    harness, factory, calls = runner(case)
    expected = AccessDenied if change == "revocation" else HandoffConflict
    with pytest.raises(expected):
        asyncio.run(
            create_agent_proposal(
                harness, case.ticket_id, AssessmentRequest(request_id=uuid4()), factory
            )
        )
    assert len(calls) == 4
    with Session(case.engine) as db:
        for model in (WorkflowRun, ActionProposal, AuditEvent, Approval, RefundOperation):
            assert db.scalar(select(func.count()).select_from(model)) == 0


@pytest.mark.parametrize("change", ["reviewer", "foreign_ticket", "disabled"])
def test_invalid_access_rejected_before_model(committed_assessment_case, change):
    from app.auth.access import AccessDenied
    from app.db.demo_data import demo_id
    from app.db.models import AccessBinding, AccessRole
    from app.services.tickets import TicketNotFound

    case = committed_assessment_case
    with Session(case.engine) as db, db.begin():
        binding = db.scalar(
            select(AccessBinding).where(AccessBinding.subject == case.identity.subject)
        )
        if change == "reviewer":
            binding.role, binding.customer_id = AccessRole.REVIEWER, None
        elif change == "disabled":
            binding.enabled = False
    harness, factory, calls = runner(case)
    ticket_id = (
        demo_id("tickets", "order_in_transit") if change == "foreign_ticket" else case.ticket_id
    )
    with pytest.raises(TicketNotFound if change == "foreign_ticket" else AccessDenied):
        asyncio.run(
            create_agent_proposal(
                harness, ticket_id, AssessmentRequest(request_id=uuid4()), factory
            )
        )
    assert not calls


def test_mutated_stored_evidence_fails_audit_seal(committed_assessment_case):
    case = committed_assessment_case
    harness, factory, _ = runner(case)
    request = AssessmentRequest(request_id=uuid4())
    first = asyncio.run(create_agent_proposal(harness, case.ticket_id, request, factory))
    with Session(case.engine) as db, db.begin():
        row = db.get(WorkflowRun, first.view.assessment.id)
        snapshot = dict(row.config_snapshot)
        snapshot["agent_evidence"] = {**snapshot["agent_evidence"], "analysis_id": str(uuid4())}
        row.config_snapshot = snapshot
    with Session(case.engine) as db, pytest.raises(HandoffConflict, match="AGENT_EVIDENCE_INVALID"):
        get_agent_evidence(db, case.identity, first.view.assessment.proposal.id)
    harness2, factory2, calls2 = runner(case)
    with pytest.raises(HandoffConflict, match="AGENT_EVIDENCE_INVALID"):
        asyncio.run(create_agent_proposal(harness2, case.ticket_id, request, factory2))
    assert not calls2


def test_concurrent_identical_requests_commit_one_proposal(committed_assessment_case, monkeypatch):
    from app.services import agent_handoff

    case = committed_assessment_case
    request = AssessmentRequest(request_id=uuid4())
    original = agent_handoff.run_analysis
    ready = 0

    async def exercise():
        barrier = asyncio.Event()
        analysis_lock = asyncio.Lock()

        async def synchronized(*args):
            nonlocal ready
            # The runner's pool-wide network assertion assumes one analysis at a time.
            # Synchronize only the final persistence race being tested here.
            async with analysis_lock:
                result = await original(*args)
            ready += 1
            if ready == 2:
                barrier.set()
            await asyncio.wait_for(barrier.wait(), 20)
            return result

        monkeypatch.setattr(agent_handoff, "run_analysis", synchronized)
        a, fa, _ = runner(case)
        b, fb, _ = runner(case)
        return await asyncio.gather(
            create_agent_proposal(a, case.ticket_id, request, fa),
            create_agent_proposal(b, case.ticket_id, request, fb),
            return_exceptions=True,
        )

    results = asyncio.run(exercise())
    assert any(not isinstance(r, Exception) and r.created for r in results), results
    for result in results:
        if isinstance(result, Exception):
            assert isinstance(result, HandoffConflict) and result.retryable
    with Session(case.engine) as db:
        assert db.scalar(select(func.count()).select_from(ActionProposal)) == 1
        assert db.scalar(select(func.count()).select_from(WorkflowRun)) == 1
        assert db.scalar(select(func.count()).select_from(RefundOperation)) == 0


def test_audit_failure_rolls_back_proposal_and_all_evidence(committed_assessment_case, monkeypatch):
    from sqlalchemy import event

    case = committed_assessment_case
    harness, factory, _ = runner(case)

    def reject(mapper, connection, row):
        if row.event_type == "agent_proposal_handoff":
            raise RuntimeError("simulated audit write failure")

    event.listen(AuditEvent, "before_insert", reject)
    try:
        with pytest.raises(RuntimeError, match="simulated audit write failure"):
            asyncio.run(
                create_agent_proposal(
                    harness, case.ticket_id, AssessmentRequest(request_id=uuid4()), factory
                )
            )
    finally:
        event.remove(AuditEvent, "before_insert", reject)
    with Session(case.engine) as db:
        for model in (WorkflowRun, ActionProposal, AuditEvent):
            assert db.scalar(select(func.count()).select_from(model)) == 0


def test_manual_assessment_key_cannot_replay_as_agent_handoff(committed_assessment_case):
    from app.services.assessments import assess_ticket

    case = committed_assessment_case
    request = AssessmentRequest(request_id=uuid4())
    with Session(case.engine) as db, db.begin():
        manual = assess_ticket(db, case.identity, case.ticket_id, request, now=case.now)
    harness, factory, calls = runner(case)
    result = asyncio.run(create_agent_proposal(harness, case.ticket_id, request, factory))
    assert result.created and len(calls) == 4
    assert result.view.assessment.id != manual.view.id
