"""Core SQLite persistence. Lane 07 assembles the aggregate Alembic tree."""

import sqlalchemy as sa
from alembic import op

revision = "0001_core"
down_revision = None
branch_labels = ("core",)
depends_on = None


def upgrade() -> None:
    op.create_table(
        "core_sessions",
        sa.Column("session_id", sa.Text(), primary_key=True),
        sa.Column("token_hash", sa.Text(), unique=True),
        sa.Column("actor_json", sa.Text()),
        sa.Column("expires_at", sa.Text()),
        sa.CheckConstraint(
            "(token_hash IS NULL AND actor_json IS NULL AND expires_at IS NULL) OR "
            "(token_hash IS NOT NULL AND actor_json IS NOT NULL AND expires_at IS NOT NULL)",
            name="core_session_auth_fields",
        ),
    )
    op.create_table(
        "core_conversations",
        sa.Column("conversation_id", sa.Text(), primary_key=True),
        sa.Column(
            "session_id", sa.Text(), sa.ForeignKey("core_sessions.session_id"), nullable=False
        ),
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("project_id", sa.Text()),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("entity_type", sa.Text()),
        sa.Column("entity_id", sa.Text()),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.Column(
            "retired", sa.Boolean(create_constraint=True), nullable=False, server_default="0"
        ),
        sa.CheckConstraint("revision BETWEEN 0 AND 1000000000000", name="core_scope_revision"),
        sa.CheckConstraint(
            "(entity_type IS NULL AND entity_id IS NULL) OR "
            "(project_id IS NOT NULL AND entity_type IS NOT NULL AND entity_id IS NOT NULL)",
            name="core_scoped_entity",
        ),
    )
    op.create_index(
        "ix_core_conversation_owner",
        "core_conversations",
        ["session_id", "actor_id", "retired", "updated_at", "conversation_id"],
    )
    op.create_table(
        "core_turns",
        sa.Column("turn_id", sa.Text(), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.Text(),
            sa.ForeignKey("core_conversations.conversation_id"),
            nullable=False,
        ),
        sa.Column("client_turn_id", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.Text()),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("response_json", sa.Text()),
        sa.UniqueConstraint("conversation_id", "client_turn_id", name="core_turn_idempotency"),
        sa.CheckConstraint("mode IN ('guide', 'assistant')", name="core_turn_mode"),
        sa.CheckConstraint(
            "(state = 'in_flight' AND fingerprint IS NOT NULL AND response_json IS NULL) OR "
            "(state IN ('final', 'cancelled', 'cancelled_unaccounted') AND "
            "fingerprint IS NOT NULL AND response_json IS NOT NULL) OR "
            "(state = 'expired' AND fingerprint IS NULL AND response_json IS NULL)",
            name="core_turn_state",
        ),
    )
    op.create_index(
        "ix_core_turn_history",
        "core_turns",
        ["conversation_id", "revision", "created_at", "turn_id"],
    )
    op.create_table(
        "core_guide_progress",
        sa.Column(
            "conversation_id",
            sa.Text(),
            sa.ForeignKey("core_conversations.conversation_id"),
            primary_key=True,
        ),
        sa.Column("scope_revision", sa.Integer(), primary_key=True),
        sa.Column("course_id", sa.Text(), primary_key=True),
        sa.Column("version", sa.Text(), primary_key=True),
        sa.Column("progress_revision", sa.Integer(), nullable=False),
        sa.Column("progress_json", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("progress_revision > 0", name="core_guide_revision"),
    )
    op.create_table(
        "core_usage",
        sa.Column("turn_id", sa.Text(), sa.ForeignKey("core_turns.turn_id"), primary_key=True),
        sa.Column("usage_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    op.create_table(
        "core_trace_events",
        sa.Column("event_id", sa.Integer(), primary_key=True),
        sa.Column("trace_id", sa.Text(), nullable=False),
        sa.Column(
            "conversation_id",
            sa.Text(),
            sa.ForeignKey("core_conversations.conversation_id"),
            nullable=False,
        ),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("event_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    op.create_index("ix_core_trace_id", "core_trace_events", ["trace_id", "event_id"])


def downgrade() -> None:
    op.drop_table("core_trace_events")
    op.drop_table("core_usage")
    op.drop_table("core_guide_progress")
    op.drop_table("core_turns")
    op.drop_table("core_conversations")
    op.drop_table("core_sessions")
