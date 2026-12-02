"""Protect in-flight proposals and bounded durable dispatch history."""

import sqlalchemy as sa
from alembic import op

revision = "0004_refund_dispatch"
down_revision = "0003_approved_workflow_state"
branch_labels = None
depends_on = None

STATES = "'pending', 'approved', 'rejected', 'expired', 'invalidated', 'executed'"


def _protect(with_counter: bool) -> None:
    allowed = "'status', 'provider_reference', 'error_code'"
    counter_check = ""
    if with_counter:
        allowed += ", 'dispatch_attempts'"
        counter_check = """
            OR (NEW.dispatch_attempts != OLD.dispatch_attempts
                AND NEW.dispatch_attempts != OLD.dispatch_attempts + 1)
        """
    op.execute(f"""
CREATE OR REPLACE FUNCTION protect_refund_request() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF (to_jsonb(NEW) - ARRAY[{allowed}]) IS DISTINCT FROM
           (to_jsonb(OLD) - ARRAY[{allowed}]) OR
           (OLD.status IN ('succeeded', 'failed') AND NEW IS DISTINCT FROM OLD)
           {counter_check} THEN
            RAISE EXCEPTION 'Refund request and terminal outcome are immutable'
                USING ERRCODE = '23514', CONSTRAINT = 'refund_operations_immutable';
        END IF;
        RETURN NEW;
    END; $$
""")


def upgrade() -> None:
    op.add_column(
        "refund_operations",
        sa.Column("dispatch_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_check_constraint(
        op.f("ck_refund_operations_dispatch_limit"),
        "refund_operations",
        "dispatch_attempts BETWEEN 0 AND 3",
    )
    op.drop_constraint(
        op.f("ck_action_proposals_proposal_status"), "action_proposals", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_action_proposals_proposal_status"),
        "action_proposals",
        f"status IN ({STATES}, 'processing')",
    )
    _protect(True)


def downgrade() -> None:
    op.execute("""
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM refund_operations WHERE dispatch_attempts > 0) THEN
        RAISE EXCEPTION 'Cannot discard refund execution history';
    END IF;
END; $$
""")
    op.drop_constraint(
        op.f("ck_action_proposals_proposal_status"), "action_proposals", type_="check"
    )
    op.create_check_constraint(
        op.f("ck_action_proposals_proposal_status"), "action_proposals", f"status IN ({STATES})"
    )
    _protect(False)
    op.drop_constraint(
        op.f("ck_refund_operations_dispatch_limit"), "refund_operations", type_="check"
    )
    op.drop_column("refund_operations", "dispatch_attempts")
