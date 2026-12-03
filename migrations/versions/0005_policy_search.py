"""English full-text index for bounded policy retrieval."""

import sqlalchemy as sa
from alembic import op

revision = "0005_policy_search"
down_revision = "0004_refund_dispatch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_policy_chunks_content_fts",
        "policy_chunks",
        [sa.text("to_tsvector('english'::regconfig, content)")],
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_index("ix_policy_chunks_content_fts", table_name="policy_chunks")
