"""MCP sign-in and audit (Phase 7, docs/MCP.md)

Five tables of the assistant's own database: registered clients, sign-in requests waiting for
"Authorise access", one-time codes, sign-ins (our token as a SHA-256 hash, the person's Horilla
token encrypted) and the audit of tool calls (who, which tool, when, the outcome; no text, no
tokens). Touches no other table, and nothing in Horilla.

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

STAMP = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "mcp_client",
        sa.Column("client_id", sa.String(), primary_key=True),
        sa.Column("info", sa.Text(), nullable=False),
        sa.Column("created_at", STAMP, nullable=False),
    )
    op.create_table(
        "mcp_pending",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("data", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.Float(), nullable=False),
    )
    op.create_table(
        "mcp_code",
        sa.Column("code_hash", sa.String(), primary_key=True),
        sa.Column("data", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.Float(), nullable=False),
    )
    op.create_table(
        "mcp_token",
        sa.Column("token_hash", sa.String(), primary_key=True),
        sa.Column("client_id", sa.String(), nullable=False),
        sa.Column("employee_id", sa.Integer(), nullable=False),
        sa.Column("data", sa.Text(), nullable=False),
        sa.Column("resource", sa.String(), nullable=False),
        sa.Column("scopes", sa.String(), nullable=False),
        sa.Column("expires_at", sa.Float(), nullable=False),
        sa.Column("revoked", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_mcp_token_employee", "mcp_token", ["employee_id"])
    op.create_table(
        "mcp_audit",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("at", STAMP, nullable=False),
        sa.Column("employee_id", sa.Integer()),
        sa.Column("user_name", sa.String()),
        sa.Column("client_id", sa.String()),
        sa.Column("tool", sa.String(), nullable=False),
        sa.Column("outcome", sa.String(), nullable=False),
        sa.Column("ms", sa.Integer(), nullable=False),
    )
    op.create_index("ix_mcp_audit_at", "mcp_audit", ["at"])


def downgrade() -> None:
    op.drop_table("mcp_audit")
    op.drop_table("mcp_token")
    op.drop_table("mcp_code")
    op.drop_table("mcp_pending")
    op.drop_table("mcp_client")
