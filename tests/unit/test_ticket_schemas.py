from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.tickets import TicketCreate, TicketQuery


def test_summary_is_stripped_but_plain_text_is_preserved():
    ticket = TicketCreate(order_id=uuid4(), category="refund", summary="  Returned <headphones>  ")
    assert ticket.summary == "Returned <headphones>"


@pytest.mark.parametrize(
    "changes",
    [
        {"summary": "   "},
        {"summary": "invalid\x00text"},
        {"summary": "x" * 4001},
        {"category": "approve_refund"},
        {"order_id": "invalid"},
        {"tenant_id": str(uuid4())},
        {"customer_id": str(uuid4())},
        {"status": "resolved"},
        {"summary": 12},
    ],
)
def test_invalid_or_spoofed_ticket_fields_are_rejected(changes):
    payload = {"order_id": uuid4(), "category": "refund", "summary": "Returned headphones"}
    with pytest.raises(ValidationError):
        TicketCreate(**(payload | changes))


@pytest.mark.parametrize(
    "changes",
    [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 10001}, {"status": "approved"}],
)
def test_list_query_is_bounded(changes):
    with pytest.raises(ValidationError):
        TicketQuery(**changes)
