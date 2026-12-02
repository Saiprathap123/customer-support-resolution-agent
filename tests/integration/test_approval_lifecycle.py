import pytest

from app.db.models import RunStatus, WorkflowRun

pytestmark = pytest.mark.postgres


def test_workflow_can_record_approval_without_claiming_execution(db, case):
    run = db.get(WorkflowRun, case.proposal.run_id)
    run.status = RunStatus.APPROVED
    db.flush()
    db.refresh(run)
    assert run.status.value == "approved"
    assert run.completed_at is None
