import sqlalchemy as sa
from alembic import op

revision = "0002_integration"
down_revision = "0001_core"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "core_operations",
        sa.Column("turn_id", sa.Text(), sa.ForeignKey("core_turns.turn_id"), primary_key=True),
        sa.Column("kind", sa.Text(), primary_key=True),
        sa.Column("operation_key", sa.Text(), primary_key=True),
        sa.CheckConstraint("kind IN ('tool', 'model', 'retrieval')"),
    )
    op.create_table(
        "core_early_cancellations",
        sa.Column("session_id", sa.Text(), sa.ForeignKey("core_sessions.session_id"), primary_key=True),
        sa.Column("conversation_id", sa.Text(), primary_key=True),
        sa.Column("client_turn_id", sa.Text(), primary_key=True),
        sa.Column("revision", sa.Integer(), primary_key=True),
        sa.Column("project_id", sa.Text(), nullable=True),
        sa.Column("turn_id", sa.Text(), nullable=False, unique=True),
    )
    op.create_table(
        "core_guide_receipts",
        sa.Column("evidence_id", sa.Text(), primary_key=True),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("conversation_id", sa.Text(), nullable=False),
        sa.Column("binding", sa.Text(), nullable=False),
        sa.Column("observed_at", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("core_guide_receipts")
    op.drop_table("core_early_cancellations")
    op.drop_table("core_operations")
