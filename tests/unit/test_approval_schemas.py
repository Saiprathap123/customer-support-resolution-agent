import pytest
from pydantic import ValidationError

from app.schemas.approvals import ApprovalQuery, ApprovalRequest, ReviewerDecision


@pytest.mark.parametrize("value", ["", "a" * 63, "A" * 64, "z" * 64, None, 1])
def test_payload_hash_must_be_an_exact_sha256_digest(value):
    with pytest.raises(ValidationError):
        ApprovalRequest(expected_payload_hash=value)


@pytest.mark.parametrize("decision", ["pending", "expired", "approve", True])
def test_only_human_approve_or_reject_decisions_are_accepted(decision):
    with pytest.raises(ValidationError):
        ReviewerDecision(expected_payload_hash="a" * 64, decision=decision)


@pytest.mark.parametrize("query", [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 10001}])
def test_reviewer_queue_is_bounded(query):
    with pytest.raises(ValidationError):
        ApprovalQuery(**query)
