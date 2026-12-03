from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy.orm import Session

from app.auth.tokens import Identity
from app.db.demo_data import DEMO_TENANT_ID
from app.db.models import AccessBinding, AccessRole, ActionProposal
from app.providers.client import MockProviderClient
from app.providers.contracts import PaymentRecord
from app.schemas.approvals import ApprovalRequest, ReviewerDecision
from app.schemas.assessments import AssessmentRequest
from app.services.approvals import decide_approval, request_approval
from app.services.assessments import assess_ticket
from mock_services.store import ProviderStore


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


@pytest.fixture
def payment_simulator(refund_case, tmp_path):
    case = refund_case
    store = ProviderStore(tmp_path / "external-payments.sqlite3")
    with Session(case.engine) as db:
        payment = db.get(ActionProposal, case.proposal.id).payload["evidence"]["payments"][0]
    state = SimpleNamespace(mode="success", writes=0, reads=0, db=None)
    # The synthetic tenant comes from the request fixture's protected payload.
    with Session(case.engine) as db:
        tenant = db.get(ActionProposal, case.proposal.id).tenant_id
    store.seed_payment(
        PaymentRecord(
            tenant_id=tenant,
            order_id=case.proposal.order_id,
            payment_reference=payment["provider_reference"],
            captured_amount_minor=249900,
        )
    )

    def handle(request):
        assert state.db is not None and not state.db.in_transaction()
        if request.url.path.startswith("/ticketing/"):
            from app.providers.contracts import TicketUpdate

            if request.method == "POST":
                state.ticket_writes = getattr(state, "ticket_writes", 0) + 1
                result = store.update_ticket(TicketUpdate.model_validate_json(request.content))
            else:
                result = store.get_ticket(tenant, UUID(request.url.path.rsplit("/", 1)[1]))
            if result is None:
                return httpx.Response(404, json={"code": "NOT_FOUND", "outcome_unknown": False})
            return httpx.Response(200, json=result.model_dump(mode="json"))
        if request.method == "POST":
            from app.providers.contracts import RefundRequest

            state.writes += 1
            if state.mode == "timeout":
                raise httpx.ReadTimeout("synthetic")
            if state.mode == "rejected":
                return httpx.Response(
                    502, json={"code": "PROVIDER_REJECTED", "outcome_unknown": False}
                )
            result = store.refund(RefundRequest.model_validate_json(request.content))
            if state.mode == "uncertain":
                return httpx.Response(
                    504, json={"code": "OUTCOME_UNKNOWN", "outcome_unknown": True}
                )
        else:
            state.reads += 1
            if getattr(state, "lookup_timeout", False):
                raise httpx.ReadTimeout("synthetic lookup timeout")
            result = store.lookup_refund(tenant, request.url.path.rsplit("/", 1)[1])
            if result is None:
                return httpx.Response(404, json={"code": "NOT_FOUND", "outcome_unknown": False})
        return httpx.Response(200, json=result.model_dump(mode="json"))

    state.transport = httpx.MockTransport(handle)
    with MockProviderClient(transport=state.transport) as client:
        yield state, client, store
