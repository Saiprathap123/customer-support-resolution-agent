from datetime import timedelta

from sqlalchemy import inspect

from app.db.demo_data import DEMO_TIME, build_demo_records, demo_id
from app.db.models import Customer, Delivery, Order, OrderItem, Payment, Return, Ticket


def test_generated_records_are_stable_and_use_fictional_contacts() -> None:
    def snapshot():
        return [
            (
                type(row).__name__,
                {attr.key: getattr(row, attr.key) for attr in inspect(type(row)).column_attrs},
            )
            for row in build_demo_records()
        ]

    assert snapshot() == snapshot()
    customers = [row for row in build_demo_records() if isinstance(row, Customer)]
    assert len(customers) >= 2
    assert all(row.email.endswith("@example.test") for row in customers)
    assert all(row.created_at == DEMO_TIME for row in build_demo_records())


def test_orders_have_matching_payments_line_totals_and_ticket_ownership() -> None:
    records = build_demo_records()
    orders = {row.id: row for row in records if isinstance(row, Order)}
    payments = {row.order_id: row for row in records if isinstance(row, Payment)}
    assert len(orders) == 8
    for order in orders.values():
        lines = [row for row in records if isinstance(row, OrderItem) and row.order_id == order.id]
        assert sum(row.paid_amount_minor for row in lines) == order.paid_amount_minor
        assert payments[order.id].amount_minor == order.paid_amount_minor
        assert payments[order.id].currency == order.currency == "INR"
    for ticket in (row for row in records if isinstance(row, Ticket)):
        assert ticket.customer_id == orders[ticket.order_id].customer_id
        assert ticket.tenant_id == orders[ticket.order_id].tenant_id


def test_scenarios_include_both_supported_and_blocked_inputs() -> None:
    records = build_demo_records()
    orders = {row.id: row for row in records if isinstance(row, Order)}
    returns = {row.order_id: row for row in records if isinstance(row, Return)}
    late = orders[demo_id("orders", "late_return")]
    assert returns[late.id].requested_at - late.delivered_at > timedelta(days=30)
    assert orders[demo_id("orders", "above_cap")].paid_amount_minor > 1000000
    assert returns[demo_id("orders", "return_in_transit")].received_at is None
    assert returns[demo_id("orders", "inspection_failed")].inspection_status == "failed"
    assert any(isinstance(row, Payment) and row.status == "pending" for row in records)
    assert any(isinstance(row, Delivery) and row.status == "in_transit" for row in records)
    assert any(isinstance(row, Ticket) and row.status == "awaiting_information" for row in records)
