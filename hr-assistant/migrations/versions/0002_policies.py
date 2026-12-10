"""policy documents, their search chunks and the audit trail

Needs the pgvector extension, which only the instance admin can create (db/enable_pgvector.sql).

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TEXTS = ARRAY(sa.Text())


def upgrade() -> None:
    found = op.get_bind().execute(sa.text("SELECT 1 FROM pg_extension WHERE extname = 'vector'"))
    if found.scalar() is None:
        raise SystemExit(
            "The pgvector extension is missing. Run db/enable_pgvector.sql as assistant_admin "
            "(README.md, Database), then try again."
        )
    op.create_table(
        "policy_document",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("company_name", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("failure", sa.Text()),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("file_kind", sa.String(8), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("reindex", sa.Boolean(), nullable=False),
        sa.Column("warnings", TEXTS, nullable=False),
        sa.Column("suggested", JSONB(), nullable=False),
        sa.Column("doc_key", sa.Text()),
        sa.Column("title", sa.Text()),
        sa.Column("version", sa.Text()),
        sa.Column("effective_from", sa.Date()),
        sa.Column("effective_to", sa.Date()),
        sa.Column("offices", TEXTS, nullable=False),
        sa.Column("contract_types", TEXTS, nullable=False),
        sa.Column("audience", sa.String(8), nullable=False),
        sa.Column("superseded_from", sa.Date()),
        sa.Column("superseded_by", sa.Uuid()),
        sa.Column("embedding_model", sa.Text()),
        sa.Column("uploaded_by", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["superseded_by"], ["policy_document.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("company_id", "sha256", name="uq_policy_document_file"),
        sa.CheckConstraint(
            "status IN ('processing', 'ready', 'published', 'withdrawn', 'failed')",
            name="ck_policy_document_status",
        ),
        sa.CheckConstraint("audience IN ('all', 'hr')", name="ck_policy_document_audience"),
        # A published document always has the details a publisher confirmed.
        sa.CheckConstraint(
            "status <> 'published' OR (doc_key IS NOT NULL AND title IS NOT NULL AND "
            "version IS NOT NULL AND effective_from IS NOT NULL AND embedding_model IS NOT NULL)",
            name="ck_policy_document_published",
        ),
    )
    op.create_table(
        "policy_chunk",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "document_id",
            sa.Uuid(),
            sa.ForeignKey("policy_document.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("section", sa.Text()),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("page", sa.Integer()),
        sa.Column("offices", TEXTS, nullable=False),
        sa.Column("suspicious", sa.Boolean(), nullable=False),
        sa.Column("embedding", Vector(384), nullable=False),
        sa.Column(
            "search",
            TSVECTOR(),
            sa.Computed("to_tsvector('english', path || ' ' || text)", persisted=True),
        ),
    )
    op.create_index("ix_policy_chunk_document", "policy_chunk", ["document_id"])
    op.create_index("ix_policy_chunk_search", "policy_chunk", ["search"], postgresql_using="gin")
    op.create_table(
        "policy_audit",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("horilla_employee_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(24), nullable=False),
        # No foreign key: the trail outlives the document.
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("document", sa.Text(), nullable=False),
    )
    op.create_index("ix_policy_audit_document", "policy_audit", ["document_id", "at"])


def downgrade() -> None:
    op.drop_table("policy_audit")
    op.drop_table("policy_chunk")
    op.drop_table("policy_document")
