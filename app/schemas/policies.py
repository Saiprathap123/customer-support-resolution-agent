from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, field_validator

from app.schemas.assessments import Digest
from app.schemas.eligibility import Evidence, Timestamp

CitationId = Annotated[str, Field(pattern=r"^pol_[0-9a-f]{64}$")]
PolicyName = Literal["refund", "damaged_item", "shipping"]


class PolicySearchRequest(Evidence):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    limit: Annotated[int, Field(ge=1, le=5)] = 3

    @field_validator("query")
    @classmethod
    def valid_text(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Query cannot contain NUL")
        return value


class RetrievalReason(StrEnum):
    FOUND = "POLICY_PASSAGES_FOUND"
    MISSING = "POLICY_UNAVAILABLE"
    AMBIGUOUS = "POLICY_AMBIGUOUS"
    DATE_MISSING = "POLICY_DATE_UNAVAILABLE"
    EMPTY_QUERY = "POLICY_QUERY_EMPTY"
    NO_MATCH = "POLICY_NO_MATCH"
    CONTEXT_LIMIT = "POLICY_CONTEXT_LIMIT"


class PolicyReference(Evidence):
    document_id: UUID
    chunk_id: UUID
    policy_name: PolicyName
    version: Annotated[str, Field(min_length=1, max_length=30)]
    section_reference: Annotated[str, Field(min_length=1, max_length=100)]
    source_uri: Annotated[str, Field(min_length=1, max_length=500)]
    effective_from: Timestamp
    effective_to: Timestamp | None
    content_sha256: Digest


class PolicyPassage(PolicyReference):
    citation_id: CitationId
    content: Annotated[str, Field(min_length=1, max_length=4000)]
    score: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
    trust_level: Literal["untrusted_policy_text"] = "untrusted_policy_text"


class PolicySearchResult(Evidence):
    retrieval_version: Literal["pg-fts-v1"] = "pg-fts-v1"
    ticket_id: UUID
    policy_name: PolicyName
    effective_at: Timestamp | None
    date_basis: Literal["confirmed_delivery", "request_time"]
    query_sha256: Digest
    reason_code: RetrievalReason
    passages: list[PolicyPassage]
    total_matches: Annotated[int, Field(ge=0)]
    has_more: bool
    context_limited: bool


class CitationSelection(Evidence):
    citation_ids: Annotated[list[CitationId], Field(min_length=1, max_length=5)]
