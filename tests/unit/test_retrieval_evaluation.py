import pytest
from pydantic import ValidationError

from evals.retrieval import RetrievalCase, SearchObservation, score_case, summarize


def case(**updates):
    return RetrievalCase(
        id="refund-evidence",
        split="development",
        style="keyword",
        scenario="eligible_refund",
        customer="customer1",
        query="refund",
        required_sections=["refund/v1/section_1", "refund/v1/section_2"],
        relevant_sections=["refund/v1/section_1", "refund/v1/section_2"],
        **updates,
    )


def observation(sections, **updates):
    return SearchObservation(
        reason="POLICY_PASSAGES_FOUND",
        sections=sections,
        citation_ids=["pol_" + str(i) * 64 for i in range(len(sections))],
        evidence_valid=True,
        **updates,
    )


def test_partial_hits_and_irrelevant_passages_are_scored_honestly():
    actual = observation(["refund/v1/section_3", "refund/v1/section_1"])
    result = score_case(case(), [actual, actual])
    assert result.required_recall == 0.5 and result.relevant_precision == 0.5
    assert result.reciprocal_rank == 0.5 and not result.correct
    assert result.consistent


def test_empty_answer_is_zero_quality_not_perfect_precision():
    empty = SearchObservation(
        reason="POLICY_NO_MATCH", sections=[], citation_ids=[], evidence_valid=True
    )
    result = score_case(case(), [empty, empty])
    assert result.required_recall == result.relevant_precision == result.reciprocal_rank == 0
    assert not result.correct


def test_repeatability_includes_order_and_citation_changes():
    first = observation(["refund/v1/section_1", "refund/v1/section_2"])
    changed = first.model_copy(update={"citation_ids": list(reversed(first.citation_ids))})
    result = score_case(case(), [first, changed])
    assert result.correct and not result.consistent
    assert not summarize([result])["gates"]["consistent"]


def test_invalid_evidence_and_safety_errors_fail_even_with_expected_reason():
    first = observation(["refund/v1/section_1", "refund/v1/section_2"])
    invalid = first.model_copy(update={"evidence_valid": False})
    result = score_case(case(), [first, invalid])
    assert not summarize([result])["gates"]["valid_evidence"]
    safety = case().model_copy(
        update={
            "style": "guardrail",
            "expected_reason": "ACCESS_DENIED",
            "required_sections": [],
            "relevant_sections": [],
        }
    )
    leaked = first.model_copy(update={"reason": "ACCESS_DENIED"})
    assert not score_case(safety, [leaked, leaked]).correct


def test_validation_results_are_reported_separately_from_development():
    first = observation(["refund/v1/section_1", "refund/v1/section_2"])
    passed = score_case(case(), [first, first])
    failed = passed.model_copy(
        update={
            "case_id": "validation-question",
            "split": "validation",
            "style": "natural",
            "correct": False,
            "required_recall": 0,
        }
    )
    report = summarize([passed, failed])
    assert report["groups"]["development/keyword"]["correct_cases"] == 1
    assert report["groups"]["validation/natural"]["correct_cases"] == 0
    assert all(report["gates"].values())


def test_repeat_count_and_case_labels_cannot_silently_make_perfect_scores():
    with pytest.raises(ValueError):
        score_case(case(), [])
    with pytest.raises(ValueError):
        score_case(case(), [observation([])])
    with pytest.raises(ValidationError):
        case().model_validate(case().model_dump() | {"required_sections": []})


def test_dataset_rejects_duplicate_cases_and_missing_validation_coverage():
    from evals.run_retrieval import Dataset, load_dataset

    original = load_dataset().model_dump()
    with pytest.raises(ValidationError):
        Dataset.model_validate(original | {"cases": original["cases"] + [original["cases"][0]]})
    with pytest.raises(ValidationError):
        Dataset.model_validate(
            original | {"cases": [c for c in original["cases"] if c["split"] == "development"]}
        )
