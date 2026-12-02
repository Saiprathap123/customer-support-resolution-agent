from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.exc import IntegrityError

from app.auth.access import AccessDenied
from app.auth.tokens import Identity
from app.db.models import (
    AccessBinding,
    AccessRole,
    ActionProposal,
    Approval,
    ApprovalDecision,
    AuditEvent,
    Order,
    RefundOperation,
    WorkflowRun,
)
from app.schemas.approvals import ApprovalCode, ApprovalQuery, ApprovalRequest, ReviewerDecision
from app.schemas.assessments import AssessmentRequest
from app.services.approvals import (
    ApprovalConflict,
    ApprovalNotFound,
    check_approval,
    decide_approval,
    get_approval,
    list_approvals,
    request_approval,
)
from app.services.assessments import assess_ticket

pytestmark = pytest.mark.postgres


@pytest.fixture
def approval_case(db, assessment_case):
    case = assessment_case
    proposal = assess_ticket(
        db, case.identity, case.ticket_id, AssessmentRequest(request_id=uuid4()), now=case.now
    ).view.proposal
    reviewer = AccessBinding(
        tenant_id=case.tenant_id,
        issuer=case.identity.issuer,
        subject="auth0|reviewer",
        role=AccessRole.REVIEWER,
    )
    db.add(reviewer)
    db.flush()
    return SimpleNamespace(
        case=case,
        proposal=proposal,
        reviewer=reviewer,
        reviewer_identity=Identity(issuer=reviewer.issuer, subject=reviewer.subject),
        request=ApprovalRequest(expected_payload_hash=proposal.payload_hash),
    )


def requested(db, ac):
    return request_approval(db, ac.case.identity, ac.proposal.id, ac.request, now=ac.case.now)


def test_pending_request_replay_has_one_fixed_deadline_and_no_money_effect(db, approval_case):
    ac = approval_case
    first = requested(db, ac)
    replay = request_approval(
        db, ac.case.identity, ac.proposal.id, ac.request, now=ac.case.now + timedelta(hours=20)
    )
    assert first.created and not replay.created
    assert first.approval.id == replay.approval.id
    assert (
        first.approval.expires_at == replay.approval.expires_at == ac.case.now + timedelta(hours=24)
    )
    assert db.scalar(select(func.count()).select_from(Approval)) == 1
    assert (
        list_approvals(db, ac.reviewer_identity, ApprovalQuery(), now=ac.case.now).items[0].id
        == first.approval.id
    )
    assert not check_approval(db, ac.case.identity, first.approval.id, now=ac.case.now).valid
    assert db.scalar(select(func.count()).select_from(RefundOperation)) == 0
    order = db.get(Order, ac.case.order_id)
    assert order.refunded_amount_minor == order.reserved_amount_minor == 0


@pytest.mark.parametrize("decision", ["approved", "rejected"])
def test_decisions_are_bound_audited_and_replayable(db, approval_case, decision):
    ac = approval_case
    pending = requested(db, ac).approval
    command = ReviewerDecision(expected_payload_hash=ac.proposal.payload_hash, decision=decision)
    result = decide_approval(
        db, ac.reviewer_identity, pending.id, command, now=ac.case.now + timedelta(hours=20)
    )
    again = decide_approval(
        db, ac.reviewer_identity, pending.id, command, now=ac.case.now + timedelta(hours=21)
    )
    assert result.approval == again.approval
    assert result.approval.expires_at == ac.case.now + timedelta(hours=24)
    assert result.approval.reviewer_binding_id == ac.reviewer.id
    assert db.get(WorkflowRun, ac.proposal.run_id).status.value == decision
    assert db.get(ActionProposal, ac.proposal.id).status.value == decision
    events = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "approval_decided")).all()
    assert len(events) == 1
    assert check_approval(
        db, ac.case.identity, pending.id, now=ac.case.now + timedelta(hours=21)
    ).valid == (decision == "approved")
    with pytest.raises(ApprovalConflict):
        decide_approval(
            db,
            ac.reviewer_identity,
            pending.id,
            ReviewerDecision(
                expected_payload_hash=ac.proposal.payload_hash,
                decision="rejected" if decision == "approved" else "approved",
            ),
            now=ac.case.now + timedelta(hours=21),
        )


def test_exact_expiry_is_not_extended_or_given_jwt_clock_skew(db, approval_case):
    ac = approval_case
    pending = requested(db, ac).approval
    result = decide_approval(
        db,
        ac.reviewer_identity,
        pending.id,
        ReviewerDecision(expected_payload_hash=ac.proposal.payload_hash, decision="approved"),
        now=pending.expires_at,
    )
    assert result.error == ApprovalCode.EXPIRED
    assert db.get(Approval, pending.id).decision == ApprovalDecision.PENDING
    assert db.get(ActionProposal, ac.proposal.id).status.value == "expired"
    assert db.get(WorkflowRun, ac.proposal.run_id).status.value == "expired"
    assert not check_approval(db, ac.case.identity, pending.id, now=pending.expires_at).valid


def test_self_review_stays_denied_after_role_change(db, approval_case):
    ac = approval_case
    pending = requested(db, ac).approval
    ac.case.binding.role, ac.case.binding.customer_id = AccessRole.REVIEWER, None
    db.flush()
    with pytest.raises(AccessDenied):
        decide_approval(
            db,
            ac.case.identity,
            pending.id,
            ReviewerDecision(expected_payload_hash=ac.proposal.payload_hash, decision="approved"),
            now=ac.case.now,
        )
    assert db.get(Approval, pending.id).decision == ApprovalDecision.PENDING


def test_hash_mismatch_does_not_modify_a_legitimate_request(db, approval_case):
    ac = approval_case
    pending = requested(db, ac).approval
    with pytest.raises(ApprovalConflict):
        decide_approval(
            db,
            ac.reviewer_identity,
            pending.id,
            ReviewerDecision(expected_payload_hash="a" * 64, decision="approved"),
            now=ac.case.now,
        )
    assert db.get(Approval, pending.id).decision == ApprovalDecision.PENDING


def test_stale_evidence_invalidates_without_recording_human_approval(db, approval_case):
    ac = approval_case
    pending = requested(db, ac).approval
    db.get(Order, ac.case.order_id).reserved_amount_minor = 1
    db.flush()
    result = decide_approval(
        db,
        ac.reviewer_identity,
        pending.id,
        ReviewerDecision(expected_payload_hash=ac.proposal.payload_hash, decision="approved"),
        now=ac.case.now,
    )
    assert result.error == ApprovalCode.STALE
    assert db.get(Approval, pending.id).decision == ApprovalDecision.PENDING
    assert db.get(ActionProposal, ac.proposal.id).status.value == "invalidated"
    assert db.get(WorkflowRun, ac.proposal.run_id).status.value == "escalated"


def test_customer_cannot_decide_or_read_queue_and_tenant_scope_is_enforced(db, approval_case):
    ac = approval_case
    pending = requested(db, ac).approval
    with pytest.raises(AccessDenied):
        list_approvals(db, ac.case.identity, ApprovalQuery(), now=ac.case.now)
    with pytest.raises(AccessDenied):
        decide_approval(
            db,
            ac.case.identity,
            pending.id,
            ReviewerDecision(expected_payload_hash=ac.proposal.payload_hash, decision="approved"),
            now=ac.case.now,
        )
    ac.reviewer.tenant_id = uuid4()
    db.flush()
    assert list_approvals(db, ac.reviewer_identity, ApprovalQuery(), now=ac.case.now).items == []
    with pytest.raises(ApprovalNotFound):
        get_approval(db, ac.reviewer_identity, pending.id, now=ac.case.now)


def test_reviewer_revocation_makes_recorded_approval_unusable(db, approval_case):
    ac = approval_case
    pending = requested(db, ac).approval
    decide_approval(
        db,
        ac.reviewer_identity,
        pending.id,
        ReviewerDecision(expected_payload_hash=ac.proposal.payload_hash, decision="approved"),
        now=ac.case.now,
    )
    ac.reviewer.enabled = False
    db.flush()
    check = check_approval(db, ac.case.identity, pending.id, now=ac.case.now)
    assert not check.valid and check.reason_code == ApprovalCode.REVOKED


def test_audit_failure_rolls_back_decision_and_statuses(db, approval_case):
    ac = approval_case
    pending = requested(db, ac).approval

    def fail_audit(session, flush_context, instances):
        for row in session.new:
            if isinstance(row, AuditEvent) and row.event_type == "approval_decided":
                row.actor = None

    event.listen(db, "before_flush", fail_audit)
    try:
        with pytest.raises(IntegrityError), db.begin_nested():
            decide_approval(
                db,
                ac.reviewer_identity,
                pending.id,
                ReviewerDecision(
                    expected_payload_hash=ac.proposal.payload_hash, decision="approved"
                ),
                now=ac.case.now,
            )
    finally:
        event.remove(db, "before_flush", fail_audit)
    assert db.get(Approval, pending.id).decision == ApprovalDecision.PENDING
    assert db.get(ActionProposal, ac.proposal.id).status.value == "pending"


def test_approval_requester_cannot_review_another_initiators_proposal(db, approval_case):
    ac = approval_case
    requester = AccessBinding(
        tenant_id=ac.case.tenant_id,
        issuer=ac.case.identity.issuer,
        subject="auth0|support-requester",
        role=AccessRole.SUPPORT,
    )
    db.add(requester)
    db.flush()
    identity = Identity(issuer=requester.issuer, subject=requester.subject)
    pending = request_approval(db, identity, ac.proposal.id, ac.request, now=ac.case.now).approval
    requester.role = AccessRole.REVIEWER
    db.flush()
    with pytest.raises(AccessDenied):
        decide_approval(
            db,
            identity,
            pending.id,
            ReviewerDecision(
                expected_payload_hash=ac.proposal.payload_hash,
                decision="approved",
            ),
            now=ac.case.now,
        )


def test_expiry_preserves_historical_decision_and_never_renews_request(db, approval_case):
    ac = approval_case
    pending = requested(db, ac).approval
    approved = decide_approval(
        db,
        ac.reviewer_identity,
        pending.id,
        ReviewerDecision(
            expected_payload_hash=ac.proposal.payload_hash,
            decision="approved",
        ),
        now=ac.case.now + timedelta(hours=20),
    ).approval
    at_expiry = pending.expires_at
    assert (
        check_approval(db, ac.case.identity, pending.id, now=at_expiry).reason_code
        == ApprovalCode.EXPIRED
    )
    result = request_approval(db, ac.case.identity, ac.proposal.id, ac.request, now=at_expiry)
    assert result.error == ApprovalCode.EXPIRED and not result.created
    historical = get_approval(db, ac.case.identity, pending.id, now=at_expiry)
    assert historical.decision == ApprovalDecision.APPROVED
    assert historical.decided_at == approved.decided_at
    assert historical.expires_at == pending.expires_at and historical.state == "expired"
    assert db.scalar(select(func.count()).select_from(Approval)) == 1


def test_clock_rollback_cannot_validate_a_future_reviewer_decision(db, approval_case):
    ac = approval_case
    pending = requested(db, ac).approval
    decide_approval(
        db,
        ac.reviewer_identity,
        pending.id,
        ReviewerDecision(
            expected_payload_hash=ac.proposal.payload_hash,
            decision="approved",
        ),
        now=ac.case.now + timedelta(hours=20),
    )
    check = check_approval(db, ac.case.identity, pending.id, now=ac.case.now + timedelta(hours=19))
    assert not check.valid and check.reason_code == ApprovalCode.FORMAT


def test_request_replay_expiring_during_evidence_read_records_expiry(
    db, approval_case, monkeypatch
):
    import app.services.approvals as approvals

    ac = approval_case
    pending = requested(db, ac).approval
    moment = [ac.case.now + timedelta(hours=23)]
    original = approvals._fresh

    def crossing_deadline(*args):
        fresh = original(*args)
        moment[0] = pending.expires_at
        return fresh

    monkeypatch.setattr(approvals, "utc_now", lambda: moment[0])
    monkeypatch.setattr(approvals, "_fresh", crossing_deadline)
    result = request_approval(db, ac.case.identity, ac.proposal.id, ac.request)
    assert result.error == ApprovalCode.EXPIRED
    assert db.get(ActionProposal, ac.proposal.id).status.value == "expired"


def test_inflight_execution_cannot_be_invalidated_by_approval_replay(db, approval_case):
    ac = approval_case
    pending = requested(db, ac).approval
    decide_approval(
        db,
        ac.reviewer_identity,
        pending.id,
        ReviewerDecision(
            expected_payload_hash=ac.proposal.payload_hash,
            decision="approved",
        ),
        now=ac.case.now,
    )
    db.get(ActionProposal, ac.proposal.id).status = "processing"
    db.get(Order, ac.case.order_id).reserved_amount_minor = ac.proposal.amount_minor
    db.flush()
    replay = requested(db, ac)
    assert replay.error is None and replay.approval.state == "processing"
    assert (
        check_approval(db, ac.case.identity, pending.id, now=ac.case.now).reason_code
        == "APPROVAL_IN_USE"
    )
    assert db.get(ActionProposal, ac.proposal.id).status.value == "processing"
