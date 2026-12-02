from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app.schemas.eligibility import RefundFacts
from app.services.eligibility import evaluate_refund

NOW = datetime(2026, 12, 2, 12, tzinfo=UTC)


@pytest.fixture
def facts():
    delivered = NOW - timedelta(days=40)
    return RefundFacts.model_validate(
        {
            "tenant_id": uuid4(),
            "ticket_id": uuid4(),
            "customer_id": uuid4(),
            "order_id": uuid4(),
            "category": "refund",
            "ticket_status": "open",
            "order_status": "delivered",
            "paid_amount_minor": 1000000,
            "refunded_amount_minor": 0,
            "reserved_amount_minor": 0,
            "currency": "INR",
            "delivered_at": delivered,
            "delivery_status": "delivered",
            "delivery_at": delivered,
            "items": [
                {"id": uuid4(), "product_id": uuid4(), "quantity": 2, "paid_amount_minor": 1000000}
            ],
            "payments": [
                {
                    "id": uuid4(),
                    "amount_minor": 1000000,
                    "currency": "INR",
                    "status": "captured",
                    "provider_reference": "synthetic-payment",
                }
            ],
            "returned": {
                "id": uuid4(),
                "status": "received",
                "requested_at": delivered + timedelta(days=30),
                "received_at": delivered + timedelta(days=31),
                "inspection_status": "passed",
            },
            "policies": [
                {
                    "id": uuid4(),
                    "name": "refund",
                    "version": "v1",
                    "effective_from": NOW - timedelta(days=365),
                    "effective_to": None,
                    "content_hash": "a" * 64,
                    "source_uri": "synthetic:refund-v1",
                }
            ],
            "refund_operations": [],
        }
    )


def modify(facts, **changes):
    return RefundFacts.model_validate(facts.model_dump() | changes)


def test_inclusive_window_cap_and_line_totals(facts):
    result = evaluate_refund(facts, now=NOW)
    assert result.outcome == "eligible" and result.financial_eligible is True
    assert result.amount_minor == 1000000  # quantity already included in the line total


def test_one_microsecond_outside_window_is_ineligible(facts):
    returned = facts.returned.model_dump() | {
        "requested_at": facts.delivered_at + timedelta(days=30, microseconds=1)
    }
    result = evaluate_refund(modify(facts, returned=returned), now=NOW)
    assert result.outcome == "ineligible" and result.reason_code == "RETURN_WINDOW_EXPIRED"


def test_above_cap_does_not_deny_financial_eligibility(facts):
    payment = facts.payments[0].model_dump() | {"amount_minor": 1000001}
    item = facts.items[0].model_dump() | {"paid_amount_minor": 1000001}
    result = evaluate_refund(
        modify(facts, paid_amount_minor=1000001, payments=[payment], items=[item]), now=NOW
    )
    assert result.outcome == "escalated" and result.financial_eligible is True
    assert result.reason_code == "EXECUTION_CAP_EXCEEDED"


@pytest.mark.parametrize(
    "changes,reason",
    [
        ({"payments": []}, "PAYMENT_MISSING"),
        ({"returned": None}, "RETURN_MISSING"),
        ({"delivery_status": "in_transit", "delivery_at": None}, "DELIVERY_UNCONFIRMED"),
        ({"refunded_amount_minor": 1}, "REFUND_ALREADY_RECORDED"),
        ({"reserved_amount_minor": 1}, "REFUND_IN_PROGRESS"),
        ({"policies": []}, "POLICY_UNAVAILABLE"),
        ({"items": []}, "ITEM_EVIDENCE_INVALID"),
        ({"category": "damaged_item"}, "DAMAGED_ITEM_REQUIRES_REVIEW"),
        ({"category": "order_status"}, "NOT_A_REFUND_CASE"),
        ({"delivery_at": NOW}, "INCONSISTENT_EVIDENCE"),
    ],
)
def test_missing_or_blocked_facts_never_allow_a_proposal(facts, changes, reason):
    result = evaluate_refund(modify(facts, **changes), now=NOW)
    assert result.reason_code == reason and result.outcome != "eligible"


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("status", "pending", "PAYMENT_NOT_CAPTURED"),
        ("amount_minor", 10, "PAYMENT_MISMATCH"),
        ("currency", "USD", "PAYMENT_MISMATCH"),
    ],
)
def test_payment_conditions_are_deterministic(facts, field, value, reason):
    payment = facts.payments[0].model_dump() | {field: value}
    assert evaluate_refund(modify(facts, payments=[payment]), now=NOW).reason_code == reason


@pytest.mark.parametrize(
    "changes,reason",
    [
        (
            {"status": "in_transit", "received_at": None, "inspection_status": "pending"},
            "RETURN_NOT_RECEIVED",
        ),
        ({"inspection_status": "pending"}, "INSPECTION_PENDING"),
        ({"inspection_status": "failed"}, "INSPECTION_FAILED"),
        (
            {"requested_at": NOW + timedelta(seconds=1), "received_at": NOW + timedelta(seconds=2)},
            "INCONSISTENT_EVIDENCE",
        ),
    ],
)
def test_return_evidence_conditions(facts, changes, reason):
    returned = facts.returned.model_dump() | changes
    assert evaluate_refund(modify(facts, returned=returned), now=NOW).reason_code == reason


def test_policy_selection_is_by_delivery_with_half_open_ranges(facts):
    old = facts.policies[0].model_dump() | {"effective_to": facts.delivered_at}
    new = old | {
        "id": uuid4(),
        "version": "v2",
        "effective_from": facts.delivered_at,
        "effective_to": None,
    }
    result = evaluate_refund(modify(facts, policies=[old, new]), now=NOW)
    assert result.reason_code == "POLICY_UNSUPPORTED"
    old["effective_to"] = facts.delivered_at + timedelta(microseconds=1)
    assert (
        evaluate_refund(modify(facts, policies=[old, new]), now=NOW).reason_code
        == "POLICY_AMBIGUOUS"
    )


@pytest.mark.parametrize(
    "status", ["submitted", "processing", "succeeded", "pending_reconciliation"]
)
def test_unsettled_or_succeeded_operations_block_new_proposals(facts, status):
    operation = {"id": uuid4(), "status": status, "amount_minor": 1000000, "currency": "INR"}
    assert (
        evaluate_refund(modify(facts, refund_operations=[operation]), now=NOW).outcome != "eligible"
    )
