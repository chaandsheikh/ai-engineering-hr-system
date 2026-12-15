"""actions with approvals: the action ledger, the append-only audit and LangGraph's checkpoints

Touches no other table. The checkpoint tables are LangGraph's own (langgraph-checkpoint-postgres,
pinned in pyproject.toml), created by its setup() on a separate autocommit connection, because
its indexes are built CONCURRENTLY.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

STAMP = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "action_request",
        sa.Column("thread_id", UUID(as_uuid=True), primary_key=True),
        sa.Column("kind", sa.String(), nullable=False),
        # From the verified login; not foreign keys, because employees live in Horilla.
        sa.Column("actor_employee_id", sa.Integer(), nullable=False),
        sa.Column("horilla_request_id", sa.Integer()),
        sa.Column("args", JSONB(), nullable=False),
        sa.Column("args_hash", sa.String(), nullable=False),
        sa.Column("card_id", UUID(as_uuid=True)),
        sa.Column("card", JSONB()),
        sa.Column("card_expires_at", STAMP),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("request_key", UUID(as_uuid=True), nullable=False, unique=True),
        sa.Column("lease_until", STAMP),
        sa.Column("created_at", STAMP, nullable=False),
        sa.Column("updated_at", STAMP, nullable=False),
        sa.CheckConstraint("kind IN ('request', 'cancel', 'decide')", name="ck_action_kind"),
        sa.CheckConstraint(
            "status IN ('open', 'confirmed', 'sending', 'waiting', 'done', 'declined', "
            "'superseded', 'failed')",
            name="ck_action_status",
        ),
    )
    op.create_index("ix_action_actor_status", "action_request", ["actor_employee_id", "status"])
    # One live manager card per request and manager, however often the panel is opened.
    op.create_index(
        "ux_action_decide_live",
        "action_request",
        ["actor_employee_id", "horilla_request_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'decide' AND status IN ('open', 'confirmed', 'sending')"),
    )
    op.create_table(
        "action_audit",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("at", STAMP, nullable=False),
        sa.Column("thread_id", UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("actor_employee_id", sa.Integer(), nullable=False),
        sa.Column("step", sa.String(), nullable=False),
        sa.Column("answer", sa.String()),
        sa.Column("args_hash", sa.String()),
        sa.Column("card_id", UUID(as_uuid=True)),
        sa.Column("card", JSONB()),
        sa.Column("horilla_status", sa.Integer()),
        sa.Column("horilla_request_id", sa.Integer()),
        sa.Column("detail", sa.String()),
        sa.Column("event_key", sa.String(), nullable=False, unique=True),
    )
    op.create_index("ix_action_audit_thread", "action_audit", ["thread_id", "id"])
    op.execute(
        """
        CREATE FUNCTION action_audit_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'action_audit is append-only';
        END $$;
        CREATE TRIGGER action_audit_no_change BEFORE UPDATE OR DELETE ON action_audit
            FOR EACH ROW EXECUTE FUNCTION action_audit_append_only();
        CREATE TRIGGER action_audit_no_truncate BEFORE TRUNCATE ON action_audit
            FOR EACH STATEMENT EXECUTE FUNCTION action_audit_append_only();
        """
    )
    from langgraph.checkpoint.postgres import PostgresSaver

    from app.actions.checkpoints import plain_url
    from app.core.config import get_settings

    with PostgresSaver.from_conn_string(plain_url(get_settings())) as saver:
        saver.setup()


def downgrade() -> None:
    op.drop_table("action_audit")
    op.execute("DROP FUNCTION action_audit_append_only()")
    op.drop_table("action_request")
    for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints", "checkpoint_migrations"):
        op.execute(f"DROP TABLE IF EXISTS {table}")
