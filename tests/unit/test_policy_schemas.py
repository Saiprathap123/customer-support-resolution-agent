import pytest
from pydantic import ValidationError

from app.schemas.policies import PolicySearchRequest


@pytest.mark.parametrize(
    "values",
    [
        {"query": " "},
        {"query": "x" * 301},
        {"query": "bad\x00text"},
        {"query": "refund", "limit": 0},
        {"query": "refund", "limit": 6},
        {"query": "refund", "tenant_id": "attacker"},
        {"query": "refund", "effective_at": "2027-01-01"},
    ],
)
def test_retrieval_parameters_are_bounded_and_cannot_choose_authority(values):
    with pytest.raises(ValidationError):
        PolicySearchRequest(**values)
