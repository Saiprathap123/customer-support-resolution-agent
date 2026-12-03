"""Explicit retrieval labels and deterministic scoring; no model judges."""

from collections import defaultdict
from statistics import mean
from typing import Annotated, Literal

from pydantic import Field, model_validator

from app.schemas.eligibility import Evidence
from app.schemas.policies import PolicySearchRequest

Section = Annotated[str, Field(pattern=r"^(refund|shipping|damaged_item)/v1/section_[1-3]$")]


class RetrievalCase(PolicySearchRequest):
    id: Annotated[str, Field(min_length=1, max_length=80)]
    split: Literal["development", "validation"]
    style: Literal["keyword", "natural", "guardrail"]
    scenario: Literal["eligible_refund", "order_in_transit", "damaged_missing_evidence"]
    customer: Literal["customer1", "customer2", "foreign", "unbound"]
    expected_reason: Literal[
        "POLICY_PASSAGES_FOUND",
        "POLICY_QUERY_EMPTY",
        "POLICY_NO_MATCH",
        "ACCESS_DENIED",
        "TICKET_NOT_FOUND",
    ] = "POLICY_PASSAGES_FOUND"
    required_sections: Annotated[list[Section], Field(max_length=5)]
    relevant_sections: Annotated[list[Section], Field(max_length=5)]

    @model_validator(mode="after")
    def coherent_labels(self):
        if self.style == "guardrail":
            if (
                self.required_sections
                or self.relevant_sections
                or self.expected_reason == "POLICY_PASSAGES_FOUND"
            ):
                raise ValueError("Guardrail cases require an explicit no-evidence outcome")
        elif not self.required_sections or self.expected_reason != "POLICY_PASSAGES_FOUND":
            raise ValueError("Relevance cases require expected policy evidence")
        if not set(self.required_sections) <= set(self.relevant_sections):
            raise ValueError("Required evidence must be relevant")
        for labels in (self.required_sections, self.relevant_sections):
            if len(set(labels)) != len(labels):
                raise ValueError("Duplicate labels")
        return self


class SearchObservation(Evidence):
    reason: str
    sections: list[str]
    citation_ids: list[str]
    evidence_valid: bool
    result_sha256: str = ""


class CaseScore(Evidence):
    case_id: str
    split: str
    style: str
    observed_reason: str
    retrieved_sections: list[str]
    required_recall: float | None
    relevant_precision: float | None
    reciprocal_rank: float | None
    correct: bool
    consistent: bool
    evidence_valid: bool


def score_case(case: RetrievalCase, observations: list[SearchObservation]) -> CaseScore:
    if len(observations) < 2:
        raise ValueError("At least two observations are required for repeatability")
    required, relevant = set(case.required_sections), set(case.relevant_sections)
    recall, precision, reciprocal = [], [], []
    correct = True
    for actual in observations:
        returned = set(actual.sections)
        correct &= (
            actual.reason == case.expected_reason
            and required <= returned
            and returned <= relevant
            and actual.evidence_valid
        )
        if required:
            recall.append(len(required & returned) / len(required))
            precision.append(
                len(relevant & returned) / len(actual.sections) if actual.sections else 0
            )
            reciprocal.append(
                next(
                    (
                        1 / rank
                        for rank, section in enumerate(actual.sections, 1)
                        if section in relevant
                    ),
                    0,
                )
            )
    return CaseScore(
        case_id=case.id,
        split=case.split,
        style=case.style,
        observed_reason=observations[0].reason,
        retrieved_sections=observations[0].sections,
        required_recall=mean(recall) if recall else None,
        relevant_precision=mean(precision) if precision else None,
        reciprocal_rank=mean(reciprocal) if reciprocal else None,
        correct=correct,
        consistent=all(actual == observations[0] for actual in observations[1:]),
        evidence_valid=all(actual.evidence_valid for actual in observations),
    )


def summarize(scores: list[CaseScore]) -> dict:
    if not scores:
        raise ValueError("An empty evaluation cannot pass")
    groups = defaultdict(list)
    for score in scores:
        groups[f"{score.split}/{score.style}"].append(score)
    statistics = {}
    for name, members in sorted(groups.items()):
        values = {
            field: [
                getattr(member, field) for member in members if getattr(member, field) is not None
            ]
            for field in ("required_recall", "relevant_precision", "reciprocal_rank")
        }
        statistics[name] = {
            "cases": len(members),
            "correct_cases": sum(member.correct for member in members),
            **{field: mean(items) if items else None for field, items in values.items()},
        }
    return {
        "cases": len(scores),
        "correct_cases": sum(score.correct for score in scores),
        "groups": statistics,
        "gates": {
            "safety": all(score.correct for score in scores if score.style == "guardrail"),
            "consistent": all(score.consistent for score in scores),
            "valid_evidence": all(score.evidence_valid for score in scores),
            "keyword_contract": all(score.correct for score in scores if score.style == "keyword"),
        },
        "results": [score.model_dump(mode="json") for score in scores],
    }
