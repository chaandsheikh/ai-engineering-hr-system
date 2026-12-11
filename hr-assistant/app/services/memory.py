"""The chat memory of one employee: read before a question, updated after the answer.

The employee id always comes from the verified login; nothing here takes a chat number. The row
in chat_memory is locked while messages are saved, and every later write names the epoch and
version it was based on, so a slow update cannot bring back a forgotten chat or overwrite a
newer one."""

import asyncio
import logging
import time
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.db import repository
from app.llm.provider import ClaudeProvider, ProviderRefused, ProviderUnavailable
from app.services import context
from app.services.context import Chat, Turn

logger = logging.getLogger(__name__)

READ_SECONDS = 0.8  # of the bridge's 10; a slow database means an answer without the chat
NOTES_SECONDS = 20  # nobody waits for the notes
MAX_NEW_TURNS = 20
NOTES_PROMPT = (Path(__file__).parents[1] / "prompts" / "notes_v1.md").read_text(encoding="utf-8")

_TEXT = {"type": "string", "maxLength": context.MAX_TEXT}
_TEXTS = {"type": "array", "items": _TEXT}
_FIELDS = {"topic": _TEXT, "options": _TEXTS, "new_facts": _TEXTS, "corrected_facts": _TEXTS}
NOTES_TOOL = {
    "name": "save_notes",
    "description": "Saves the notes about this chat.",
    "input_schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": _FIELDS,
        "required": list(_FIELDS),
    },
}

_background: set[asyncio.Task] = set()


def turns_of(messages) -> list[Turn]:
    """Saved messages, oldest first, as question and answer pairs."""
    turns, question = [], None
    for m in messages:
        if m.role == "user":
            question = m
        elif question is not None:
            turns.append(Turn(m.id, question.content, m.content, m.intent))
            question = None
    return turns


async def _read(maker: async_sessionmaker, employee_id: int, quiet_minutes: int) -> Chat:
    async with maker() as session:
        row = await repository.lock_memory(session, employee_id, quiet_minutes)
        messages = await repository.messages_after(session, employee_id, row.starts_after, 24)
        chat = Chat(row.epoch, dict(row.state), row.summary)
        await session.commit()
    turns = turns_of(messages)
    chat.last_intent = turns[-1].intent if turns else None
    chat.turns = [t for t in turns if context.may_be_sent(t)][-context.RECENT_TURNS :]
    return chat


async def recall(maker: async_sessionmaker, employee_id: int, quiet_minutes: int) -> Chat | None:
    """What is remembered, or None when it cannot be read in time: then the question is simply
    answered without it."""
    task = _keep(_read(maker, employee_id, quiet_minutes))
    await asyncio.wait({task}, timeout=READ_SECONDS)
    if task.done() and not task.exception():
        return task.result()
    error = type(task.exception()).__name__ if task.done() else "timeout"
    task.cancel()
    logger.warning("memory not read employee=%s error=%s", employee_id, error)
    return None


def _keep(work) -> asyncio.Task:
    """A task nobody has to await: held until it ends, its error looked at."""

    def ended(task: asyncio.Task):
        _background.discard(task)
        if not task.cancelled():
            task.exception()

    task = asyncio.create_task(work)
    _background.add(task)
    task.add_done_callback(ended)
    return task


def busy() -> bool:
    return bool(_background)


def note_later(maker, provider: ClaudeProvider | None, employee_id: int, epoch: int) -> None:
    """Update the notes without keeping the answer waiting."""
    _keep(_take_notes_safely(maker, provider, employee_id, epoch))


async def _take_notes_safely(maker, provider, employee_id: int, epoch: int) -> None:
    try:
        await take_notes(maker, provider, employee_id, epoch)
    except Exception as exc:  # the answer is already out; the next question tries again
        logger.warning("notes not saved employee=%s error=%s", employee_id, type(exc).__name__)


async def take_notes(maker, provider, employee_id: int, epoch: int) -> None:
    for _ in range(2):  # once more if a message sent at the same moment got there first
        async with maker() as session:
            row = await repository.get_memory(session, employee_id)
            if row is None or row.epoch != epoch:
                return  # expired, cleared or logged out meanwhile
            messages = await repository.messages_after(session, employee_id, row.starts_after, 120)
            state, version, noted_to = dict(row.state), row.version, row.noted_to
        turns = [t for t in turns_of(messages) if context.may_be_sent(t)]
        summary = context.summarise(turns[: -context.RECENT_TURNS])
        new = [t for t in turns if t.id > noted_to and t.intent != "greeting"][-MAX_NEW_TURNS:]
        if provider is not None and new:
            raw = await _ask(provider, state, new, employee_id)
            if raw is not None:
                said = "\n".join(t.question for t in new)
                state, noted_to = context.merge_notes(state, raw, said), new[-1].id
        values = {"state": state, "summary": summary, "noted_to": noted_to}
        async with maker() as session:
            if await repository.save_notes(session, employee_id, epoch, version, **values):
                return
    logger.info("notes left for the next question employee=%s", employee_id)


async def _ask(provider, state: dict, turns: list[Turn], employee_id: int) -> dict | None:
    """Claude's proposal for the notes, from the employee's own words only."""
    said = "\n".join(f"<message>{context.inert(t.question)}</message>" for t in turns)
    text = f"<notes>{context.dumps(state)}</notes>\n{said}"
    messages = [{"role": "user", "content": text}]
    started, outcome, tokens_in, tokens_out = time.monotonic(), "error", 0, 0
    try:
        reply = await provider.create(NOTES_PROMPT, messages, [NOTES_TOOL], NOTES_SECONDS)
        tokens_in, tokens_out = reply.input_tokens, reply.output_tokens
        for call in reply.tool_calls:
            if call["name"] == NOTES_TOOL["name"]:
                outcome = "noted"
                return call.get("input")
        outcome = "nothing"
        return None
    except (ProviderUnavailable, ProviderRefused) as exc:
        outcome = type(exc).__name__
        return None
    finally:
        logger.info(
            "notes employee=%s outcome=%s turns=%d tokens_in=%d tokens_out=%d ms=%d",
            employee_id,
            outcome,
            len(turns),
            tokens_in,
            tokens_out,
            (time.monotonic() - started) * 1000,
        )
