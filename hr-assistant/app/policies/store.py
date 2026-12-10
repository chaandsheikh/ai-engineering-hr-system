"""Every SQL statement about policy documents. The one rule of who may read what is VISIBLE: both
searches and the last check before Claude use it, so there is a single place to read it."""

import hashlib
import uuid
from datetime import UTC, date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import bindparam, delete, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import EMBEDDING_DIMENSIONS, PolicyAudit, PolicyChunk, PolicyDocument
from app.policies.models import EMBEDDING_MODEL
from app.policies.reader import Reader

# Which chunks one reader may see today. A fact Horilla did not give is NULL here, and
# "NULL = ANY(...)" is never true, so a missing office shows only documents for every office.
VISIBLE = """
    d.status = 'published'
    AND d.embedding_model = :model
    AND d.company_id = :company
    AND d.effective_from <= :today
    AND (d.effective_to IS NULL OR d.effective_to >= :today)
    AND (d.superseded_from IS NULL OR d.superseded_from > :today)
    AND (cardinality(d.offices) = 0 OR CAST(:office AS text) = ANY(d.offices))
    AND (cardinality(c.offices) = 0 OR CAST(:office AS text) = ANY(c.offices))
    AND (cardinality(d.contract_types) = 0 OR CAST(:contract AS text) = ANY(d.contract_types))
    AND (d.audience = 'all' OR :is_hr)
"""
FROM = "FROM policy_chunk c JOIN policy_document d ON d.id = c.document_id"
COLUMNS = """c.id, c.section, c.title, c.path, c.text, c.page, c.suspicious, c.offices,
    d.id AS document_id, d.doc_key, d.title AS document, d.version"""

BY_MEANING = text(
    f"SELECT {COLUMNS} {FROM} WHERE {VISIBLE} ORDER BY c.embedding <=> :vector, c.id LIMIT :n"
).bindparams(bindparam("vector", type_=Vector(EMBEDDING_DIMENSIONS)))

# plainto_tsquery asks for every word; a question rarely uses them all, so OR them and rank.
BY_KEYWORD = text(
    f"""
    WITH q AS (
        SELECT NULLIF(replace(plainto_tsquery('english', :question)::text, ' & ', ' | '), '')
               ::tsquery AS query
    )
    SELECT {COLUMNS} {FROM}, q
    WHERE {VISIBLE} AND c.search @@ q.query
    ORDER BY ts_rank_cd(c.search, q.query, 1) DESC, c.id LIMIT :n
    """
)
STILL_VISIBLE = text(f"SELECT c.id {FROM} WHERE {VISIBLE} AND c.id = ANY(:ids)")


def today() -> date:
    return datetime.now(UTC).date()


def _facts(reader: Reader) -> dict:
    return {
        "model": EMBEDDING_MODEL,
        "company": reader.company_id,
        "office": reader.office,
        "contract": reader.contract,
        "is_hr": reader.is_hr,
        "today": today(),
    }


async def by_meaning(session: AsyncSession, reader: Reader, vector: list[float], n: int) -> list:
    rows = await session.execute(BY_MEANING, _facts(reader) | {"vector": vector, "n": n})
    return list(rows.mappings())


async def by_keyword(session: AsyncSession, reader: Reader, question: str, n: int) -> list:
    rows = await session.execute(BY_KEYWORD, _facts(reader) | {"question": question, "n": n})
    return list(rows.mappings())


async def still_visible(session: AsyncSession, reader: Reader, ids: list[int]) -> set[int]:
    return set(await session.scalars(STILL_VISIBLE, _facts(reader) | {"ids": ids}))


# --- publishing -----------------------------------------------------------------------------


class Conflict(Exception):
    """The document is not in a state that allows this. The message is safe to show."""


def status_of(d: PolicyDocument) -> str:
    """What the publisher sees: 'superseded' is a published version whose end date has come."""
    if d.status == "published" and d.superseded_from and d.superseded_from <= today():
        return "superseded"
    return d.status


def audit(session: AsyncSession, employee_id: int, action: str, d: PolicyDocument) -> None:
    label = f"{d.title} v{d.version}" if d.title else d.file_name
    session.add(
        PolicyAudit(
            horilla_employee_id=employee_id,
            action=action,
            document_id=d.id,
            company_id=d.company_id,
            document=label,
        )
    )


async def find_same_file(session, company_id: int, sha256: str) -> PolicyDocument | None:
    return await session.scalar(
        select(PolicyDocument).where(
            PolicyDocument.company_id == company_id, PolicyDocument.sha256 == sha256
        )
    )


async def list_documents(session, company_id: int) -> list[PolicyDocument]:
    rows = await session.scalars(
        select(PolicyDocument)
        .where(PolicyDocument.company_id == company_id)
        .order_by(PolicyDocument.created_at.desc())
    )
    return list(rows)


async def get_document(session, company_id: int, id_: uuid.UUID, lock=False):
    """The document, or None when it is missing or belongs to another company."""
    query = select(PolicyDocument).where(
        PolicyDocument.id == id_, PolicyDocument.company_id == company_id
    )
    return await session.scalar(query.with_for_update() if lock else query)


async def chunks_of(session, id_: uuid.UUID) -> list:
    columns = (PolicyChunk.section, PolicyChunk.title, PolicyChunk.page, PolicyChunk.offices)
    rows = await session.execute(
        select(*columns).where(PolicyChunk.document_id == id_).order_by(PolicyChunk.position)
    )
    return list(rows.mappings())


async def audit_of(session, id_: uuid.UUID) -> list[PolicyAudit]:
    rows = await session.scalars(
        select(PolicyAudit).where(PolicyAudit.document_id == id_).order_by(PolicyAudit.id)
    )
    return list(rows)


async def publish(session, employee_id: int, d: PolicyDocument, details: dict) -> None:
    """Confirm the details and make the document searchable. The version with the latest start
    date wins; older ones stop on that date, in this same transaction. Publishing an older
    version later never brings it back."""
    if d.status not in ("ready", "withdrawn"):
        raise Conflict(f"This document is {status_of(d)}, so it can't be published.")
    if d.embedding_model != EMBEDDING_MODEL:
        raise Conflict("This document was indexed with another model. Please reindex it first.")
    # One publisher at a time per document key, so two versions can't both stay current.
    key = hashlib.sha256(f"{d.company_id}:{details['doc_key']}".encode()).digest()[:8]
    await session.execute(
        select(func.pg_advisory_xact_lock(int.from_bytes(key, "big", signed=True)))
    )
    published = await _published(session, d.company_id, details["doc_key"], d.id)
    if any(o.version == details["version"] for o in published):
        raise Conflict(f"Version {details['version']} of this document is already published.")
    for name, value in details.items():
        setattr(d, name, value)
    d.status, d.superseded_from, d.superseded_by = "published", None, None
    d.updated_at = datetime.now(UTC)
    for other in published:
        if other.effective_from <= d.effective_from:
            if other.superseded_from is None or other.superseded_from > d.effective_from:
                other.superseded_from, other.superseded_by = d.effective_from, d.id
                audit(session, employee_id, "superseded", other)
        elif d.superseded_from is None or other.effective_from < d.superseded_from:
            d.superseded_from, d.superseded_by = other.effective_from, other.id
    audit(session, employee_id, "published", d)
    await session.commit()


async def _published(session, company_id: int, doc_key: str, but: uuid.UUID) -> list:
    rows = await session.scalars(
        select(PolicyDocument).where(
            PolicyDocument.company_id == company_id,
            PolicyDocument.doc_key == doc_key,
            PolicyDocument.status == "published",
            PolicyDocument.id != but,
        )
    )
    return list(rows)


async def _release_future(session, d: PolicyDocument) -> None:
    """Withdrawing a version that has not started yet must not end the one it would replace."""
    if d.status != "published" or d.effective_from <= today():
        return
    rest = await _published(session, d.company_id, d.doc_key, d.id)
    for old in [o for o in rest if o.superseded_by == d.id]:
        later = [o for o in rest if o.effective_from > old.effective_from]
        successor = min(later, key=lambda o: o.effective_from, default=None)
        old.superseded_from = successor.effective_from if successor else None
        old.superseded_by = successor.id if successor else None


async def withdraw(session, employee_id: int, d: PolicyDocument) -> None:
    if d.status != "published":
        raise Conflict(f"This document is {status_of(d)}, so it can't be withdrawn.")
    await _release_future(session, d)
    d.status, d.updated_at = "withdrawn", datetime.now(UTC)
    audit(session, employee_id, "withdrawn", d)
    await session.commit()


async def remove(session, employee_id: int, d: PolicyDocument) -> None:
    await _release_future(session, d)
    audit(session, employee_id, "deleted", d)
    await session.execute(delete(PolicyDocument).where(PolicyDocument.id == d.id))
    await session.commit()


async def replace_chunks(session, id_: uuid.UUID, rows: list[dict], values: dict) -> bool:
    """Swap a document's chunks in one transaction, so a search sees all old or all new ones.
    False when the document was deleted meanwhile."""
    locked = await session.scalar(
        select(PolicyDocument).where(PolicyDocument.id == id_).with_for_update()
    )
    if locked is None:
        return False
    await session.execute(delete(PolicyChunk).where(PolicyChunk.document_id == id_))
    session.add_all(PolicyChunk(document_id=id_, position=i, **row) for i, row in enumerate(rows))
    for name, value in values.items():
        setattr(locked, name, value)
    locked.embedding_model, locked.failure = EMBEDDING_MODEL, None
    locked.attempts, locked.reindex = 0, False
    if locked.status == "processing":
        locked.status = "ready"
    locked.updated_at = datetime.now(UTC)
    await session.commit()
    return True


async def next_to_process(session) -> PolicyDocument | None:
    """The oldest upload still processing, or a document waiting to be reindexed."""
    return await session.scalar(
        select(PolicyDocument)
        .where(or_(PolicyDocument.status == "processing", PolicyDocument.reindex.is_(True)))
        .order_by(PolicyDocument.updated_at)
        .limit(1)
    )
