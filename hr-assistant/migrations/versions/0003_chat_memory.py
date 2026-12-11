"""chat memory: one small row per employee

Adds one table and touches no other, so the saved conversations are not involved.

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_memory",
        # From the verified login; not a foreign key, because employees live in Horilla.
        sa.Column("horilla_employee_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("state", JSONB(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("starts_after", sa.BigInteger(), nullable=False),
        sa.Column("noted_to", sa.BigInteger(), nullable=False),
        sa.Column("epoch", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("last_active", sa.DateTime(timezone=True), nullable=False),
        # The app keeps below these; the table refuses anything that grows past them.
        sa.CheckConstraint("octet_length(state::text) <= 2000", name="ck_chat_memory_state"),
        sa.CheckConstraint("char_length(summary) <= 600", name="ck_chat_memory_summary"),
    )


def downgrade() -> None:
    op.drop_table("chat_memory")
