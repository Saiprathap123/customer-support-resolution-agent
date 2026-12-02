from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.auth.tokens import Identity
from app.db.demo_data import DEMO_TENANT_ID
from app.db.models import AccessBinding, AccessRole
from app.schemas.approvals import ApprovalRequest, ReviewerDecision
from app.schemas.assessments import AssessmentRequest
from app.services.approvals import decide_approval, request_approval
from app.services.assessments import assess_ticket


@pytest.fixture
def refund_case(committed_assessment_case):
    case = committed_assessment_case
    reviewer = Identity(issuer=case.identity.issuer, subject="auth0|refund-reviewer")
    with Session(case.engine) as db, db.begin():
        binding = AccessBinding(
            tenant_id=DEMO_TENANT_ID,
            issuer=reviewer.issuer,
            subject=reviewer.subject,
            role=AccessRole.REVIEWER,
        )
        db.add(binding)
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
        decide_approval(
            db,
            reviewer,
            approval.id,
            ReviewerDecision(
                expected_payload_hash=proposal.payload_hash,
                decision="approved",
            ),
            now=case.now,
        )
        reviewer_id = binding.id
    return SimpleNamespace(
        **vars(case),
        proposal=proposal,
        approval=approval,
        reviewer=reviewer,
        reviewer_id=reviewer_id,
    )
