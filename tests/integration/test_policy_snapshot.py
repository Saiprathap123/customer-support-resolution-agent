import pytest
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from app.db.models import AccessBinding, PolicyChunk, PolicyDocument
from app.schemas.policies import PolicySearchRequest
from app.services.policy_retrieval import search_policy
from app.services.tickets import TicketNotFound

pytestmark = pytest.mark.postgres


def test_policy_citation_is_independent_of_database_display_timezone(db, assessment_case):
    case = assessment_case
    request = PolicySearchRequest(query="refund approval")
    first = search_policy(db, case.identity, case.ticket_id, request, now=case.now)
    db.execute(text("SET LOCAL TIME ZONE 'Asia/Kolkata'"))
    changed_zone = search_policy(db, case.identity, case.ticket_id, request, now=case.now)
    assert changed_zone.passages[0].citation_id == first.passages[0].citation_id


def test_policy_text_and_version_are_from_one_statement_snapshot(committed_assessment_case):
    case = committed_assessment_case
    request = PolicySearchRequest(query="refund approval")
    with Session(case.engine) as db:
        original = search_policy(db, case.identity, case.ticket_id, request, now=case.now)
    original_passage = original.passages[0]
    edited = []

    def edit_after_snapshot(connection, cursor, statement, parameters, context, executemany):
        if "WITH scope AS" not in statement or edited:
            return
        edited.append(True)
        with Session(case.engine) as writer, writer.begin():
            writer.get(PolicyDocument, original_passage.document_id).source_uri = "synthetic:new"
            writer.get(PolicyChunk, original_passage.chunk_id).content = "refund approval changed"

    event.listen(case.engine, "after_cursor_execute", edit_after_snapshot)
    try:
        with Session(case.engine) as db:
            result = search_policy(db, case.identity, case.ticket_id, request, now=case.now)
        assert edited and result.passages[0] == original_passage
    finally:
        event.remove(case.engine, "after_cursor_execute", edit_after_snapshot)
    with Session(case.engine) as db:
        fresh = search_policy(db, case.identity, case.ticket_id, request, now=case.now)
    assert fresh.passages[0].source_uri == "synthetic:new"
    assert fresh.passages[0].content == "refund approval changed"
    assert fresh.passages[0].citation_id != original_passage.citation_id


def test_revocation_between_membership_resolution_and_search_hides_ticket(
    committed_assessment_case,
):
    case = committed_assessment_case
    revoked = []

    def revoke_after_resolution(connection, cursor, statement, parameters, context, executemany):
        if "FROM access_bindings" not in statement or revoked:
            return
        revoked.append(True)
        with Session(case.engine) as writer, writer.begin():
            writer.scalar(
                select(AccessBinding).where(AccessBinding.subject == case.identity.subject)
            ).enabled = False

    event.listen(case.engine, "after_cursor_execute", revoke_after_resolution)
    try:
        with Session(case.engine) as db, pytest.raises(TicketNotFound):
            search_policy(
                db, case.identity, case.ticket_id, PolicySearchRequest(query="refund"), now=case.now
            )
        assert revoked
    finally:
        event.remove(case.engine, "after_cursor_execute", revoke_after_resolution)
