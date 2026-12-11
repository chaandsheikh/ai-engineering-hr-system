"""Every query filters by the verified Horilla employee id, so one user can never reach
another user's conversation, whatever id a client sends."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, exists, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ChatMemory, Conversation, Message

QUIET_MINUTES = 30  # unless the caller passes its setting


async def latest_conversation(session: AsyncSession, employee_id: int) -> Conversation | None:
    result = await session.execute(
        select(Conversation)
        .where(Conversation.horilla_employee_id == employee_id)
        .order_by(Conversation.updated_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def save_exchange(
    session: AsyncSession,
    employee_id: int,
    question: str,
    reply: str,
    intent: str,
    epoch: int | None = None,
    quiet_minutes: int = QUIET_MINUTES,
) -> uuid.UUID:
    """Store one question and its answer in the user's current conversation, in one transaction.
    `epoch` is the chat the question belonged to: if that chat was forgotten meanwhile (logout,
    Clear chat, a quiet time), the exchange is still saved but never remembered."""
    try:
        memory = await lock_memory(session, employee_id, quiet_minutes)
        conversation = await latest_conversation(session, employee_id)
        if conversation is None:
            conversation = Conversation(horilla_employee_id=employee_id)
            session.add(conversation)
        conversation.updated_at = datetime.now(UTC)
        await session.flush()
        session.add(
            Message(conversation_id=conversation.id, role="user", content=question, intent=intent)
        )
        await session.flush()  # the question first: the ids keep the order
        answer = Message(
            conversation_id=conversation.id, role="assistant", content=reply, intent=intent
        )
        session.add(answer)
        await session.flush()
        if epoch is not None and epoch != memory.epoch:
            memory.starts_after = answer.id
        memory.last_active = datetime.now(UTC)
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
    """Everything this person said to the assistant, and what was remembered of it; the messages
    go with their conversation."""
    memory = await lock_memory(session, employee_id)
    await session.execute(
        delete(Conversation).where(Conversation.horilla_employee_id == employee_id)
    )
    await _empty(session, memory)
    await session.commit()


async def purge_older_than(session: AsyncSession, days: int) -> int:
    """Messages by their own date, so a chat in daily use is trimmed too; then empty chats."""
    cutoff = datetime.now(UTC) - timedelta(days=days)
    result = await session.execute(delete(Message).where(Message.created_at < cutoff))
    await session.execute(
        delete(Conversation).where(
            Conversation.updated_at < cutoff,
            ~exists().where(Message.conversation_id == Conversation.id),
        )
    )
    await session.commit()
    return result.rowcount or 0


# ---- chat memory ----------------------------------------------------------------------------


def _last_message_id(employee_id):
    """The newest saved message of this employee, 0 without one."""
    return (
        select(func.coalesce(func.max(Message.id), 0))
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.horilla_employee_id == employee_id)
    )


async def get_memory(session: AsyncSession, employee_id: int) -> ChatMemory | None:
    return await session.get(ChatMemory, employee_id)


async def lock_memory(
    session: AsyncSession, employee_id: int, quiet_minutes: int = QUIET_MINUTES
) -> ChatMemory:
    """This employee's row, locked until the transaction ends, and already emptied if the chat
    has been quiet too long. A first row starts after everything saved before it."""
    # Never keep an answer waiting for another question of the same person.
    await session.execute(text("SET LOCAL lock_timeout = '1s'"))
    last = (await session.execute(_last_message_id(employee_id))).scalar_one()
    await session.execute(
        insert(ChatMemory)
        .values(
            horilla_employee_id=employee_id,
            state={},
            summary="",
            starts_after=last,
            noted_to=last,
            epoch=1,
            version=1,
            last_active=datetime.now(UTC),
        )
        .on_conflict_do_nothing()
    )
    memory = (
        await session.execute(
            select(ChatMemory)
            .where(ChatMemory.horilla_employee_id == employee_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if memory.last_active < datetime.now(UTC) - timedelta(minutes=quiet_minutes):
        await _empty(session, memory)
    return memory


async def _empty(session: AsyncSession, memory: ChatMemory) -> None:
    """Forget the chat. The new epoch makes any update still under way come to nothing."""
    last = (await session.execute(_last_message_id(memory.horilla_employee_id))).scalar_one()
    memory.state, memory.summary = {}, ""
    memory.starts_after = memory.noted_to = max(last, memory.starts_after)
    memory.epoch += 1
    memory.last_active = datetime.now(UTC)


async def forget_chat(session: AsyncSession, employee_id: int) -> None:
    """Logout: the saved messages stay readable in the panel, but nothing is remembered."""
    await _empty(session, await lock_memory(session, employee_id))
    await session.commit()


async def forget_quiet_chats(session: AsyncSession, minutes: int) -> int:
    """Every chat that has been quiet for this long. A quiet chat is also emptied when it is next
    read (lock_memory); this makes sure that nothing is left lying in the table."""
    result = await session.execute(
        update(ChatMemory)
        .where(
            ChatMemory.last_active < datetime.now(UTC) - timedelta(minutes=minutes),
            (ChatMemory.state != {}) | (ChatMemory.summary != ""),
        )
        .values(
            state={},
            summary="",
            epoch=ChatMemory.epoch + 1,
            starts_after=_last_message_id(ChatMemory.horilla_employee_id)
            .correlate(ChatMemory)
            .scalar_subquery(),
        )
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    return result.rowcount or 0


async def messages_after(
    session: AsyncSession, employee_id: int, after: int, limit: int
) -> list[Message]:
    """The employee's newest messages of the current chat, oldest first."""
    result = await session.execute(
        select(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.horilla_employee_id == employee_id, Message.id > after)
        .order_by(Message.id.desc())
        .limit(limit)
    )
    return list(reversed(result.scalars().all()))


async def save_notes(
    session: AsyncSession, employee_id: int, epoch: int, version: int, **values
) -> bool:
    """False if the row changed since it was read: someone else's notes are not overwritten."""
    result = await session.execute(
        update(ChatMemory)
        .where(
            ChatMemory.horilla_employee_id == employee_id,
            ChatMemory.epoch == epoch,
            ChatMemory.version == version,
        )
        .values(version=version + 1, **values)
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    return bool(result.rowcount)
