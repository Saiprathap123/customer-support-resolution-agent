from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event
from uuid import uuid4

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from app.auth.tokens import Identity
from app.db.demo_data import DEMO_TENANT_ID
from app.db.models import AccessBinding, AccessRole, ActionProposal, Approval, AuditEvent, Order
from app.schemas.approvals import ApprovalCode, ApprovalRequest, ReviewerDecision
from app.schemas.assessments import AssessmentRequest
from app.services.approvals import (
    ApprovalConflict,
    check_approval,
    decide_approval,
    request_approval,
)
from app.services.assessments import assess_ticket

pytestmark = pytest.mark.postgres


@pytest.fixture
def committed_approval(committed_assessment_case):
    case = committed_assessment_case
    reviewers = [
        Identity(issuer=case.identity.issuer, subject=f"auth0|reviewer-{i}") for i in range(2)
    ]
    with Session(case.engine) as db, db.begin():
        for identity in reviewers:
            db.add(
                AccessBinding(
                    tenant_id=DEMO_TENANT_ID,
                    issuer=identity.issuer,
                    subject=identity.subject,
                    role=AccessRole.REVIEWER,
                )
            )
        proposal = assess_ticket(
            db, case.identity, case.ticket_id, AssessmentRequest(request_id=uuid4()), now=case.now
        ).view.proposal
        approval = request_approval(
            db,
            case.identity,
            proposal.id,
            ApprovalRequest(expected_payload_hash=proposal.payload_hash),
            now=case.now,
        ).approval
    return case, proposal, approval, reviewers


def test_conflicting_reviewers_cannot_overwrite_or_duplicate_decisions(committed_approval):
    case, proposal, approval, reviewers = committed_approval
    barrier = Barrier(2)

    def review(index):
        barrier.wait(timeout=5)
        with Session(case.engine) as db:
            try:
                with db.begin():
                    result = decide_approval(
                        db,
                        reviewers[index],
                        approval.id,
                        ReviewerDecision(
                            expected_payload_hash=proposal.payload_hash,
                            decision="approved" if index == 0 else "rejected",
                        ),
                        now=case.now,
                    )
                return result.approval.decision.value
            except ApprovalConflict as exc:
                return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(review, [0, 1]))
    assert outcomes.count(ApprovalCode.RECORDED) == 1
    with Session(case.engine) as db:
        assert db.scalar(select(func.count()).select_from(Approval)) == 1
        assert (
            db.scalar(
                select(func.count())
                .select_from(AuditEvent)
                .where(AuditEvent.event_type == "approval_decided")
            )
            == 1
        )


def test_deadline_is_checked_after_waiting_for_order_lock(committed_approval, monkeypatch):
    case, proposal, approval, reviewers = committed_approval
    reached_lock = Event()
    moment = [case.now]
    monkeypatch.setattr("app.services.approvals.utc_now", lambda: moment[0])

    def before_sql(connection, cursor, statement, parameters, context, executemany):
        if "FROM orders" in statement and "FOR UPDATE" in statement:
            reached_lock.set()

    def review():
        with Session(case.engine) as db, db.begin():
            return decide_approval(
                db,
                reviewers[0],
                approval.id,
                ReviewerDecision(
                    expected_payload_hash=proposal.payload_hash,
                    decision="approved",
                ),
            )

    with Session(case.engine) as holder, holder.begin():
        holder.scalar(select(Order).where(Order.id == proposal.order_id).with_for_update())
        event.listen(case.engine, "before_cursor_execute", before_sql)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(review)
            try:
                assert reached_lock.wait(timeout=5)
                moment[0] = approval.requested_at + timedelta(hours=24)
                holder.commit()
                result = future.result(timeout=10)
            finally:
                event.remove(case.engine, "before_cursor_execute", before_sql)
    assert result.error == ApprovalCode.EXPIRED


def test_validation_refreshes_state_after_a_concurrent_invalidation(committed_approval):
    case, proposal, approval, reviewers = committed_approval
    with Session(case.engine) as db, db.begin():
        decide_approval(
            db,
            reviewers[0],
            approval.id,
            ReviewerDecision(
                expected_payload_hash=proposal.payload_hash,
                decision="approved",
            ),
            now=case.now,
        )
    changed = []

    def after_sql(connection, cursor, statement, parameters, context, executemany):
        if not changed and "JOIN action_proposals" in statement and "FROM approvals" in statement:
            changed.append(True)
            with Session(case.engine) as writer, writer.begin():
                writer.scalar(select(Order).where(Order.id == proposal.order_id).with_for_update())
                writer.get(ActionProposal, proposal.id).status = "invalidated"

    event.listen(case.engine, "after_cursor_execute", after_sql)
    try:
        with Session(case.engine) as db, db.begin():
            check = check_approval(db, case.identity, approval.id, now=case.now)
    finally:
        event.remove(case.engine, "after_cursor_execute", after_sql)
    assert changed
    assert not check.valid and check.reason_code == ApprovalCode.STALE


def test_downgrade_cannot_erase_or_relabel_approved_workflows(committed_approval):
    from alembic import command
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    from app.db.models import WorkflowRun
    from tests.integration.helpers import migration_config

    case, proposal, approval, reviewers = committed_approval
    with Session(case.engine) as db, db.begin():
        decide_approval(
            db,
            reviewers[0],
            approval.id,
            ReviewerDecision(
                expected_payload_hash=proposal.payload_hash,
                decision="approved",
            ),
            now=case.now,
        )
    with case.engine.connect() as connection:
        original_revision = connection.scalar(text("SELECT version_num FROM alembic_version"))
    with pytest.raises(DBAPIError), case.engine.begin() as connection:
        command.downgrade(migration_config(connection), "0002_access_bindings")
    with Session(case.engine) as db:
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == original_revision
        assert db.get(WorkflowRun, proposal.run_id).status.value == "approved"
