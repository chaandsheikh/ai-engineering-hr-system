"""The action ledger and the audit, in ai_assistant_db. Every query names the thread or the verified
employee id; a status only moves forward through a conditional UPDATE, so two clicks, two tabs or
two processes can never both win the same step."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import ActionAudit, ActionRequest

Maker = async_sessionmaker[AsyncSession]
LIVE = ("open", "confirmed", "sending")


async def audit(
    maker: Maker,
    row: ActionRequest,
    step: str,
    key: str | None = None,
    actor: int | None = None,
    **fields,
) -> None:
    """Append one step. `key` makes a step that a re-run node repeats count once; steps that may
    rightly happen many times (refusals) get a new key each time."""
    values = dict(
        at=datetime.now(UTC),
        thread_id=row.thread_id,
        kind=row.kind,
        actor_employee_id=actor if actor is not None else row.actor_employee_id,
        step=step,
        event_key=f"{row.thread_id}:{key}" if key else f"{row.thread_id}:{step}:{uuid.uuid4()}",
        **fields,
    )
    async with maker() as session:
        await session.execute(
            insert(ActionAudit)
            .values(**values)
            .on_conflict_do_nothing(index_elements=["event_key"])
        )
        await session.commit()


async def add(maker: Maker, row: ActionRequest) -> ActionRequest | None:
    """Insert a new thread; None when a live manager card for that request already exists."""
    async with maker() as session:
        values = row.model_dump()
        done = await session.execute(
            insert(ActionRequest)
            .values(**values)
            .on_conflict_do_nothing()
            .returning(ActionRequest.thread_id)
        )
        await session.commit()
        return row if done.first() else None


async def get(maker: Maker, thread_id: uuid.UUID) -> ActionRequest | None:
    async with maker() as session:
        return await session.get(ActionRequest, thread_id)


async def change(
    maker: Maker, thread_id: uuid.UUID, *, when: tuple[str, ...] | None = None, **values
) -> bool:
    """Set values; with `when`, only if the status is one of those. True if a row changed."""
    query = update(ActionRequest).where(ActionRequest.thread_id == thread_id)
    if when:
        query = query.where(ActionRequest.status.in_(when))
    async with maker() as session:
        done = await session.execute(
            query.values(**values, updated_at=datetime.now(UTC)).returning(ActionRequest.thread_id)
        )
        await session.commit()
        return done.first() is not None


async def claim(
    maker: Maker, thread_id: uuid.UUID, card_id: uuid.UUID, args_hash: str, now: datetime
) -> bool:
    """The one statement a yes must win: this card, these details, still open, not expired."""
    query = (
        update(ActionRequest)
        .where(
            ActionRequest.thread_id == thread_id,
            ActionRequest.status == "open",
            ActionRequest.card_id == card_id,
            ActionRequest.args_hash == args_hash,
            ActionRequest.card_expires_at > now,
        )
        .values(status="confirmed", updated_at=now)
        .returning(ActionRequest.thread_id)
    )
    async with maker() as session:
        done = await session.execute(query)
        await session.commit()
        return done.first() is not None


async def lease(maker: Maker, thread_id: uuid.UUID, now: datetime, seconds: float) -> bool:
    """Only one run of a thread's graph at a time, across processes. A lease that was never
    given back (the process died) runs out by itself."""
    query = (
        update(ActionRequest)
        .where(ActionRequest.thread_id == thread_id)
        .where((ActionRequest.lease_until.is_(None)) | (ActionRequest.lease_until < now))
        .values(lease_until=now + timedelta(seconds=seconds))
        .returning(ActionRequest.thread_id)
    )
    async with maker() as session:
        done = await session.execute(query)
        await session.commit()
        return done.first() is not None


async def give_back(maker: Maker, thread_id: uuid.UUID) -> None:
    async with maker() as session:
        await session.execute(
            update(ActionRequest)
            .where(ActionRequest.thread_id == thread_id)
            .values(lease_until=None)
        )
        await session.commit()


async def rows(
    maker: Maker, actor: int, kinds: tuple[str, ...], statuses: tuple[str, ...]
) -> list[ActionRequest]:
    async with maker() as session:
        result = await session.execute(
            select(ActionRequest)
            .where(
                ActionRequest.actor_employee_id == actor,
                ActionRequest.kind.in_(kinds),
                ActionRequest.status.in_(statuses),
            )
            .order_by(ActionRequest.created_at)
        )
        return list(result.scalars())


async def waiting_for(maker: Maker, request_id: int) -> list[ActionRequest]:
    """The employee's own request threads still waiting for a decision on this Horilla id."""
    async with maker() as session:
        result = await session.execute(
            select(ActionRequest).where(
                ActionRequest.kind == "request",
                ActionRequest.status == "waiting",
                ActionRequest.horilla_request_id == request_id,
            )
        )
        return list(result.scalars())
