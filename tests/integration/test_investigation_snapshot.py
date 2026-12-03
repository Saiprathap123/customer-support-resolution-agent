import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.db.demo_data import demo_id
from app.db.models import Order, Payment
from app.services.investigation import read_case_snapshot

pytestmark = pytest.mark.postgres


def test_order_and_payment_share_one_statement_snapshot(committed_assessment_case):
    case = committed_assessment_case
    edited = []

    def edit_after_snapshot(connection, cursor, statement, parameters, context, executemany):
        if "FROM tickets t JOIN orders" not in statement or edited:
            return
        edited.append(True)
        with Session(case.engine) as writer, writer.begin():
            writer.get(Order, demo_id("orders", "eligible_refund")).paid_amount_minor = 449900
            writer.scalar(
                select(Payment).where(Payment.order_id == demo_id("orders", "eligible_refund"))
            ).amount_minor = 449900

    event.listen(case.engine, "after_cursor_execute", edit_after_snapshot)
    try:
        with Session(case.engine) as db:
            _, facts = read_case_snapshot(db, case.identity, case.ticket_id, now=case.now)
        assert edited and facts.order.paid_amount_minor == facts.payments[0].amount_minor == 249900
    finally:
        event.remove(case.engine, "after_cursor_execute", edit_after_snapshot)
    with Session(case.engine) as db:
        _, fresh = read_case_snapshot(db, case.identity, case.ticket_id, now=case.now)
    assert fresh.order.paid_amount_minor == fresh.payments[0].amount_minor == 449900
