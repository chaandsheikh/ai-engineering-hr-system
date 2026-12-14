"""The assistant's own tables, in ai_assistant_db only. No Horilla data model is mirrored:
horilla_employee_id is a plain integer from Horilla's /api/v1/mobile/home/, not a foreign key."""

import uuid
from datetime import UTC, date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlmodel import Field, SQLModel


def _now() -> datetime:
    return datetime.now(UTC)


class Conversation(SQLModel, table=True):
    __table_args__ = (
        Index("ix_conversation_employee_updated", "horilla_employee_id", "updated_at"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    horilla_employee_id: int = Field(nullable=False)
    created_at: datetime = Field(
        default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    updated_at: datetime = Field(
        default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class Message(SQLModel, table=True):
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="ck_message_role"),
        Index("ix_message_conversation_created", "conversation_id", "created_at"),
    )

    id: int | None = Field(default=None, sa_column=Column(BigInteger, Identity(), primary_key=True))
    conversation_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("conversation.id", ondelete="CASCADE"), nullable=False)
    )
    role: str = Field(max_length=16, nullable=False)
    content: str = Field(nullable=False)
    intent: str | None = Field(default=None, max_length=32)
    created_at: datetime = Field(
        default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class ChatMemory(SQLModel, table=True):
    """What the assistant remembers of one employee's current chat: only their own words
    (app/services/context.py). Emptied after a quiet time, at logout and by Clear chat."""

    __tablename__ = "chat_memory"

    horilla_employee_id: int = Field(
        sa_column=Column(Integer, primary_key=True, autoincrement=False)
    )
    state: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    summary: str = ""
    # Messages up to this id are never sent to Claude.
    starts_after: int = Field(sa_column=Column(BigInteger, nullable=False))
    noted_to: int = Field(sa_column=Column(BigInteger, nullable=False))
    epoch: int = 1  # goes up when the chat is forgotten
    version: int = 1  # goes up with every update of the notes
    last_active: datetime = Field(
        default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


EMBEDDING_DIMENSIONS = 384


def _texts() -> Column:
    return Column(ARRAY(Text), nullable=False)


class PolicyDocument(SQLModel, table=True):
    """One version of a policy document. Nothing is searchable until a publisher has confirmed
    its details and status is 'published' (app/policies/store.py)."""

    __tablename__ = "policy_document"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    company_id: int
    company_name: str
    status: str = "processing"  # processing, ready, published, withdrawn, failed
    failure: str | None = None
    file_name: str
    file_kind: str  # pdf, docx, md
    sha256: str
    attempts: int = 0
    reindex: bool = False
    warnings: list[str] = Field(default_factory=list, sa_column=_texts())
    suggested: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    doc_key: str | None = None
    title: str | None = None
    version: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    offices: list[str] = Field(default_factory=list, sa_column=_texts())  # empty = all
    contract_types: list[str] = Field(default_factory=list, sa_column=_texts())  # empty = all
    audience: str = "all"  # all, hr
    superseded_from: date | None = None
    superseded_by: uuid.UUID | None = None
    embedding_model: str | None = None
    uploaded_by: int
    created_at: datetime = Field(
        default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    updated_at: datetime = Field(
        default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class PolicyChunk(SQLModel, table=True):
    """One rule. Its dates, company and audience are read through document_id, so a chunk can
    never disagree with its document; `offices` narrows it further."""

    __tablename__ = "policy_chunk"

    id: int | None = Field(default=None, sa_column=Column(BigInteger, Identity(), primary_key=True))
    document_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("policy_document.id", ondelete="CASCADE"), nullable=False)
    )
    position: int
    section: str | None = None
    title: str
    path: str
    text: str
    page: int | None = None
    offices: list[str] = Field(default_factory=list, sa_column=_texts())
    suspicious: bool = False
    embedding: list[float] = Field(sa_column=Column(Vector(EMBEDDING_DIMENSIONS), nullable=False))


class PolicyAudit(SQLModel, table=True):
    """Who did what to which document, and when. Kept after a document is deleted."""

    __tablename__ = "policy_audit"

    id: int | None = Field(default=None, sa_column=Column(BigInteger, Identity(), primary_key=True))
    at: datetime = Field(
        default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    horilla_employee_id: int
    action: str
    document_id: uuid.UUID
    company_id: int
    document: str


class ActionRequest(SQLModel, table=True):
    """One action, one LangGraph thread (docs/ACTIONS.md): the exact details, the card a yes is
    bound to, and the send ledger with its request key. Who acts is the verified login."""

    __tablename__ = "action_request"

    thread_id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    kind: str  # request, cancel, decide
    actor_employee_id: int
    horilla_request_id: int | None = None
    args: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    args_hash: str = ""
    card_id: uuid.UUID | None = None
    card: dict | None = Field(default=None, sa_column=Column(JSONB))
    card_expires_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    # open, confirmed, sending, waiting, done, declined, superseded, failed
    status: str = "open"
    request_key: uuid.UUID = Field(default_factory=uuid.uuid4, unique=True)
    lease_until: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    created_at: datetime = Field(
        default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    updated_at: datetime = Field(
        default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class ActionAudit(SQLModel, table=True):
    """Every step of every action, append-only (a trigger refuses UPDATE, DELETE and TRUNCATE).
    Ids, hashes, the card, the answer and Horilla's status: never message text or tokens."""

    __tablename__ = "action_audit"

    id: int | None = Field(default=None, sa_column=Column(BigInteger, Identity(), primary_key=True))
    at: datetime = Field(
        default_factory=_now, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    thread_id: uuid.UUID
    kind: str
    actor_employee_id: int
    step: str
    answer: str | None = None
    args_hash: str | None = None
    card_id: uuid.UUID | None = None
    card: dict | None = Field(default=None, sa_column=Column(JSONB))
    horilla_status: int | None = None
    horilla_request_id: int | None = None
    detail: str | None = None
    event_key: str = Field(unique=True)
