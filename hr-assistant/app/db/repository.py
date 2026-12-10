"""Every query filters by the verified Horilla employee id, so one user can never reach
another user's conversation, whatever id a client sends."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Conversation, Message


async def latest_conversation(session: AsyncSession, employee_id: int) -> Conversation | None:
    result = await session.execute(
        select(Conversation)
        .where(Conversation.horilla_employee_id == employee_id)
        .order_by(Conversation.updated_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def save_exchange(
    session: AsyncSession, employee_id: int, question: str, reply: str, intent: str
) -> uuid.UUID:
    """Store one question and its answer in the user's current conversation, in one transaction."""
    try:
        conversation = await latest_conversation(session, employee_id)
        if conversation is None:
            conversation = Conversation(horilla_employee_id=employee_id)
            session.add(conversation)
        conversation.updated_at = datetime.now(UTC)
        await session.flush()
        session.add(
            Message(conversation_id=conversation.id, role="user", content=question, intent=intent)
        )
        session.add(
            Message(conversation_id=conversation.id, role="assistant", content=reply, intent=intent)
        )
        await session.commit()
        return conversation.id
    except Exception:
        await session.rollback()
        raise


async def recent_messages(
    session: AsyncSession, employee_id: int, limit: int = 50
) -> tuple[uuid.UUID | None, list[Message]]:
    conversation = await latest_conversation(session, employee_id)
    if conversation is None:
        return None, []
    result = await session.execute(
        select(Message)
        .where(Message.conversation_id == conversation.id)
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(limit)
    )
    return conversation.id, list(reversed(result.scalars().all()))


async def delete_conversations(session: AsyncSession, employee_id: int) -> None:
    """Everything this person said to the assistant; the messages go with their conversation."""
    await session.execute(
        delete(Conversation).where(Conversation.horilla_employee_id == employee_id)
    )
    await session.commit()


async def purge_older_than(session: AsyncSession, days: int) -> int:
    cutoff = datetime.now(UTC) - timedelta(days=days)
    result = await session.execute(delete(Conversation).where(Conversation.updated_at < cutoff))
    await session.commit()
    return result.rowcount or 0
