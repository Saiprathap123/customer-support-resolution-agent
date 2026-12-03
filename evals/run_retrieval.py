"""Evaluate frozen synthetic queries; no application settings or hosted calls."""

from datetime import UTC
from hashlib import sha256
from importlib.resources import files
from typing import Annotated, Literal
from uuid import uuid5

from pydantic import Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.access import AccessDenied
from app.auth.tokens import Identity
from app.db.demo_data import DEMO_NAMESPACE, DEMO_TENANT_ID, DEMO_TIME, build_demo_records, demo_id
from app.db.models import AccessBinding, AccessRole, PolicyChunk, PolicyDocument
from app.schemas.eligibility import Evidence
from app.schemas.policies import PolicyReference, PolicySearchRequest
from app.services.policy_retrieval import resolve_citations, search_policy
from app.services.refund_facts import digest
from app.services.tickets import TicketNotFound
from evals.retrieval import RetrievalCase, SearchObservation, score_case, summarize

ISSUER = "https://retrieval-eval.example.invalid/"


class Dataset(Evidence):
    version: Literal["retrieval-v1"]
    corpus_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    cases: Annotated[list[RetrievalCase], Field(min_length=6, max_length=100)]

    @model_validator(mode="after")
    def complete_splits(self):
        if len({case.id for case in self.cases}) != len(self.cases):
            raise ValueError("Duplicate case IDs")
        expected = {
            (split, style)
            for split in ("development", "validation")
            for style in ("keyword", "natural", "guardrail")
        }
        if {(case.split, case.style) for case in self.cases} != expected:
            raise ValueError("Every split requires keyword, natural and guardrail cases")
        return self


def load_dataset() -> Dataset:
    return Dataset.model_validate_json(
        files("evals").joinpath("datasets/retrieval-v1.json").read_bytes()
    )


def corpus_digest(documents: list[PolicyDocument], chunks: list[PolicyChunk]) -> str:
    return digest(
        [
            {
                "id": str(doc.id),
                "tenant_id": str(doc.tenant_id),
                "name": doc.name,
                "version": doc.version,
                "source_uri": doc.source_uri,
                "effective_from": doc.effective_from.astimezone(UTC).isoformat(),
                "effective_to": doc.effective_to.astimezone(UTC).isoformat()
                if doc.effective_to
                else None,
                "chunks": [
                    {
                        "id": str(chunk.id),
                        "section": chunk.section_reference,
                        "content": chunk.content,
                    }
                    for chunk in sorted(chunks, key=lambda c: str(c.id))
                    if chunk.document_id == doc.id
                ],
            }
            for doc in sorted(documents, key=lambda d: str(d.id))
        ]
    )


def seed_evaluation(db: Session) -> None:
    """Only call inside a disposable, migrated evaluation schema."""
    for record in build_demo_records():
        db.add(record)
        db.flush()
    for subject, customer in (("customer1", "1"), ("customer2", "2"), ("foreign", None)):
        db.add(
            AccessBinding(
                tenant_id=DEMO_TENANT_ID if customer else uuid5(DEMO_NAMESPACE, "eval-foreign"),
                issuer=ISSUER,
                subject=subject,
                role=AccessRole.CUSTOMER if customer else AccessRole.REVIEWER,
                customer_id=demo_id("customers", customer) if customer else None,
            )
        )
    db.flush()


def observe(db: Session, case: RetrievalCase) -> SearchObservation:
    try:
        result = search_policy(
            db,
            Identity(issuer=ISSUER, subject=case.customer),
            demo_id("tickets", case.scenario),
            PolicySearchRequest(query=case.query, limit=case.limit),
            now=DEMO_TIME,
        )
    except (AccessDenied, TicketNotFound) as exc:
        return SearchObservation(
            reason="ACCESS_DENIED" if isinstance(exc, AccessDenied) else "TICKET_NOT_FOUND",
            sections=[],
            citation_ids=[],
            evidence_valid=True,
        )
    sections, citations = [], []
    valid = True
    for passage in result.passages:
        reference = PolicyReference(
            **{name: getattr(passage, name) for name in PolicyReference.model_fields}
        )
        expected_id = "pol_" + digest(
            {"tenant_id": str(DEMO_TENANT_ID), **reference.model_dump(mode="json")}
        )
        valid &= (
            passage.citation_id == expected_id
            and passage.content_sha256 == sha256(passage.content.encode("utf-8")).hexdigest()
        )
        sections.append(f"{passage.policy_name}/{passage.version}/{passage.section_reference}")
        citations.append(passage.citation_id)
    valid &= len(set(citations)) == len(citations) and len(set(sections)) == len(sections)
    # Validate exact-result membership, as future generated citation selections must do.
    if citations:
        valid &= resolve_citations(result, citations) == result.passages
    return SearchObservation(
        reason=result.reason_code.value,
        sections=sections,
        citation_ids=citations,
        evidence_valid=valid,
        result_sha256=digest(result.model_dump(mode="json")),
    )


def evaluate(db: Session, dataset: Dataset, *, repeats: int = 20) -> dict:
    if type(repeats) is not int or not 2 <= repeats <= 100:
        raise ValueError("Repeats must be between 2 and 100")
    documents = list(
        db.scalars(select(PolicyDocument).where(PolicyDocument.tenant_id == DEMO_TENANT_ID))
    )
    chunks = list(db.scalars(select(PolicyChunk).where(PolicyChunk.tenant_id == DEMO_TENANT_ID)))
    if corpus_digest(documents, chunks) != dataset.corpus_sha256:
        raise ValueError("Policy corpus differs from the frozen evaluation fixture")
    scores = [
        score_case(case, [observe(db, case) for _ in range(repeats)]) for case in dataset.cases
    ]
    return {
        "evaluation": dataset.version,
        "retrieval_version": "pg-fts-v1",
        "dataset_sha256": digest(dataset.model_dump(mode="json")),
        "corpus_sha256": dataset.corpus_sha256,
        "fixture_time": DEMO_TIME.isoformat(),
        "repeats": repeats,
        "provider_calls": 0,
        "all_cases_correct": all(score.correct for score in scores),
        "summary": summarize(scores),
    }
