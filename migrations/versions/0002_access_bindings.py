"""Explicit identity membership and audit events outside workflow runs."""

import sqlalchemy as sa
from alembic import op

revision = "0002_access_bindings"
down_revision = "0001_business_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "access_bindings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("issuer", sa.String(500), nullable=False),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column(
            "role",
            sa.Enum(
                "customer",
                "support",
                "reviewer",
                native_enum=False,
                create_constraint=True,
                name="access_role",
            ),
            nullable=False,
        ),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_access_bindings")),
        sa.UniqueConstraint("tenant_id", "id", name=op.f("uq_access_bindings_tenant_id_id")),
        sa.UniqueConstraint("issuer", "subject", name=op.f("uq_access_bindings_issuer_subject")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            name=op.f("fk_access_bindings_tenant_id_customer_id_customers"),
        ),
        sa.CheckConstraint(
            "(role = 'customer' AND customer_id IS NOT NULL) OR "
            "(role IN ('support', 'reviewer') AND customer_id IS NULL)",
            name=op.f("ck_access_bindings_role_customer_binding"),
        ),
        sa.CheckConstraint(
            "length(issuer) > 0 AND length(subject) > 0",
            name=op.f("ck_access_bindings_identity_nonempty"),
        ),
    )
    op.create_index(
        "ix_access_bindings_tenant_customer", "access_bindings", ["tenant_id", "customer_id"]
    )
    op.alter_column("audit_events", "run_id", existing_type=sa.Uuid(), nullable=True)


def downgrade() -> None:
    # SET NOT NULL fails if runless audit evidence exists. Never delete evidence to downgrade.
    op.alter_column("audit_events", "run_id", existing_type=sa.Uuid(), nullable=False)
    op.drop_table("access_bindings")
