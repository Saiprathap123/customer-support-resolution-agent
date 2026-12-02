"""Distinguish approved proposals from financial processing."""

from alembic import op

revision = "0003_approved_workflow_state"
down_revision = "0002_access_bindings"
branch_labels = None
depends_on = None

STATES = (
    "started",
    "awaiting_information",
    "awaiting_approval",
    "processing",
    "pending_reconciliation",
    "completed",
    "rejected",
    "expired",
    "escalated",
    "failed",
)


def _constraint(states: tuple[str, ...]) -> str:
    return "status IN (" + ", ".join(f"'{state}'" for state in states) + ")"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_workflow_runs_run_status"), "workflow_runs", type_="check")
    op.create_check_constraint(
        op.f("ck_workflow_runs_run_status"), "workflow_runs", _constraint(STATES + ("approved",))
    )


def downgrade() -> None:
    # Constraint creation refuses downgrade while approved runs exist; no evidence deletion.
    op.drop_constraint(op.f("ck_workflow_runs_run_status"), "workflow_runs", type_="check")
    op.create_check_constraint(
        op.f("ck_workflow_runs_run_status"), "workflow_runs", _constraint(STATES)
    )
