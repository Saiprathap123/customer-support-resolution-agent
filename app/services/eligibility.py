"""Registered synthetic policy in deterministic code; no DB, model or provider calls."""

from datetime import datetime, timedelta

from pydantic import TypeAdapter

from app.db.models import (
    DeliveryStatus,
    InspectionStatus,
    OrderStatus,
    PaymentStatus,
    RefundStatus,
    ReturnStatus,
    TicketCategory,
)
from app.schemas.eligibility import EligibilityResult, Outcome, Reason, RefundFacts, Timestamp

RULESET = "synthetic-refund-v1"
RETURN_WINDOW = timedelta(days=30)
EXECUTION_CAP_MINOR = 1_000_000


def evaluate_refund(facts: RefundFacts, *, now: datetime) -> EligibilityResult:
    now = TypeAdapter(Timestamp).validate_python(now)

    def result(outcome: Outcome, reason: Reason, **fields: object) -> EligibilityResult:
        return EligibilityResult(outcome=outcome, reason_code=reason, **fields)

    if facts.category == TicketCategory.ORDER_STATUS:
        return result(Outcome.NOT_APPLICABLE, Reason.NOT_REFUND)
    if facts.category == TicketCategory.DAMAGED_ITEM:
        return result(Outcome.ESCALATED, Reason.DAMAGE)
    if (
        facts.order_status != OrderStatus.DELIVERED
        or facts.delivery_status != DeliveryStatus.DELIVERED
        or facts.delivered_at is None
        or facts.delivery_at is None
    ):
        return result(Outcome.AWAITING_INFORMATION, Reason.DELIVERY)
    delivered = facts.delivered_at
    if (
        delivered != facts.delivery_at
        or delivered > now
        or facts.currency != "INR"
        or facts.paid_amount_minor <= 0
        or facts.refunded_amount_minor + facts.reserved_amount_minor > facts.paid_amount_minor
    ):
        return result(Outcome.ESCALATED, Reason.INCONSISTENT)
    policies = [
        policy
        for policy in facts.policies
        if policy.name == "refund"
        and policy.effective_from <= delivered
        and (policy.effective_to is None or delivered < policy.effective_to)
    ]
    if not policies:
        return result(Outcome.ESCALATED, Reason.POLICY_MISSING)
    if len(policies) != 1:
        return result(Outcome.ESCALATED, Reason.POLICY_AMBIGUOUS)
    policy = policies[0]
    if policy.version != "v1":
        return result(
            Outcome.ESCALATED,
            Reason.POLICY_UNSUPPORTED,
            policy_document_id=policy.id,
            policy_version=policy.version,
        )

    def decision(outcome: Outcome, reason: Reason, **fields: object) -> EligibilityResult:
        return result(
            outcome, reason, policy_document_id=policy.id, policy_version=policy.version, **fields
        )

    if facts.refunded_amount_minor > 0:
        return decision(Outcome.INELIGIBLE, Reason.REFUNDED, financial_eligible=False)
    if facts.reserved_amount_minor > 0 or any(
        row.status != RefundStatus.FAILED for row in facts.refund_operations
    ):
        return decision(Outcome.ESCALATED, Reason.RESERVED)
    if (
        not facts.items
        or any(item.quantity <= 0 or item.paid_amount_minor <= 0 for item in facts.items)
        or sum(item.paid_amount_minor for item in facts.items) != facts.paid_amount_minor
    ):
        return decision(Outcome.ESCALATED, Reason.ITEM_INVALID)
    if not facts.payments:
        return decision(Outcome.AWAITING_INFORMATION, Reason.PAYMENT_MISSING)
    if len(facts.payments) != 1:
        return decision(Outcome.ESCALATED, Reason.PAYMENT_MISMATCH)
    payment = facts.payments[0]
    if payment.status != PaymentStatus.CAPTURED:
        return decision(Outcome.AWAITING_INFORMATION, Reason.PAYMENT_NOT_CAPTURED)
    if payment.currency != facts.currency or payment.amount_minor != facts.paid_amount_minor:
        return decision(Outcome.ESCALATED, Reason.PAYMENT_MISMATCH)
    returned = facts.returned
    if returned is None:
        return decision(Outcome.AWAITING_INFORMATION, Reason.RETURN_MISSING)
    if (
        returned.requested_at < delivered
        or returned.requested_at > now
        or (
            returned.received_at is not None
            and (returned.received_at < returned.requested_at or returned.received_at > now)
        )
    ):
        return decision(Outcome.ESCALATED, Reason.INCONSISTENT)
    if returned.requested_at > delivered + RETURN_WINDOW:
        return decision(Outcome.INELIGIBLE, Reason.RETURN_LATE, financial_eligible=False)
    if returned.status != ReturnStatus.RECEIVED or returned.received_at is None:
        return decision(Outcome.AWAITING_INFORMATION, Reason.RETURN_NOT_RECEIVED)
    if returned.inspection_status == InspectionStatus.PENDING:
        return decision(Outcome.AWAITING_INFORMATION, Reason.INSPECTION_PENDING)
    if returned.inspection_status != InspectionStatus.PASSED:
        return decision(Outcome.INELIGIBLE, Reason.INSPECTION_FAILED, financial_eligible=False)
    return decision(
        Outcome.ESCALATED if facts.paid_amount_minor > EXECUTION_CAP_MINOR else Outcome.ELIGIBLE,
        Reason.CAP_EXCEEDED if facts.paid_amount_minor > EXECUTION_CAP_MINOR else Reason.ELIGIBLE,
        financial_eligible=True,
        amount_minor=facts.paid_amount_minor,
        currency=facts.currency,
    )
