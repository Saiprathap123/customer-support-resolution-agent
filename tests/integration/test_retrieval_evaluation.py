import pytest
from sqlalchemy import func, select

from app.db.models import AuditEvent, RefundOperation, WorkflowRun
from evals.run_retrieval import evaluate, load_dataset, seed_evaluation

pytestmark = pytest.mark.postgres


def test_frozen_corpus_reports_quality_misses_and_passes_safety_repeatability(db):
    seed_evaluation(db)
    report = evaluate(db, load_dataset(), repeats=2)
    assert report["summary"]["cases"] == 26
    assert all(report["summary"]["gates"].values())
    assert report["summary"]["groups"]["validation/natural"]["correct_cases"] < 4
    assert report["summary"]["correct_cases"] < 26
    assert report["all_cases_correct"] is False
    assert report["provider_calls"] == 0 and len(report["dataset_sha256"]) == 64
    assert report == evaluate(db, load_dataset(), repeats=2)
    for model in (AuditEvent, RefundOperation, WorkflowRun):
        assert db.scalar(select(func.count()).select_from(model)) == 0


def test_frozen_labels_and_each_cases_quality_cannot_silently_regress(db):
    import json
    from importlib.resources import files

    baseline = json.loads(files("evals").joinpath("reports/retrieval-v1-baseline.json").read_text())
    seed_evaluation(db)
    report = evaluate(db, load_dataset(), repeats=2)
    assert report["dataset_sha256"] == baseline["dataset_sha256"]
    assert report["corpus_sha256"] == baseline["corpus_sha256"]
    previous = {case["case_id"]: case for case in baseline["summary"]["results"]}
    for actual in report["summary"]["results"]:
        before = previous[actual["case_id"]]
        for field in ("required_recall", "relevant_precision", "reciprocal_rank"):
            if before[field] is not None:
                assert actual[field] >= before[field], (actual["case_id"], field)
        if before["correct"]:
            assert actual["correct"], actual["case_id"]


def test_changed_corpus_cannot_be_reported_as_frozen_baseline(db):
    from app.db.models import PolicyChunk

    seed_evaluation(db)
    db.scalar(select(PolicyChunk)).content += " Changed policy."
    db.flush()
    with pytest.raises(ValueError, match="corpus"):
        evaluate(db, load_dataset(), repeats=2)


def test_cli_rolls_back_evaluation_schema_and_can_run_again(migrated_engine, capsys):
    from sqlalchemy import text

    from scripts.evaluate_retrieval import main

    def evaluation_schemas():
        with migrated_engine.connect() as connection:
            return set(
                connection.scalars(
                    text("SELECT nspname FROM pg_namespace WHERE nspname LIKE 'eval_retrieval_%'")
                )
            )

    before = evaluation_schemas()
    assert main(["--run", "--repeats", "2"]) == 0
    assert evaluation_schemas() == before
    assert main(["--run", "--repeats", "2"]) == 0
    assert evaluation_schemas() == before
    assert main(["--run", "--repeats", "2", "--require-all-correct"]) == 1
    assert evaluation_schemas() == before
    assert '"provider_calls": 0' in capsys.readouterr().out
