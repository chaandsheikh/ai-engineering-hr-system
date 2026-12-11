"""Runs by itself inside the app: forgets quiet chats every minute and, at start-up and then every
hour, deletes messages older than RETENTION_DAYS."""

import asyncio
import logging

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import Settings
from app.db.repository import forget_quiet_chats, purge_older_than

logger = logging.getLogger(__name__)


async def clean_once(maker: async_sessionmaker, settings: Settings, purge: bool) -> None:
    async with maker() as session:
        forgotten = await forget_quiet_chats(session, settings.chat_quiet_minutes)
        removed = await purge_older_than(session, settings.retention_days) if purge else 0
    if forgotten or removed:
        logger.info("cleanup chats_forgotten=%d messages_deleted=%d", forgotten, removed)


async def run(maker: async_sessionmaker, settings: Settings) -> None:
    minute, purge_due = 0, True
    while True:
        purge_due = purge_due or minute % 60 == 0
        try:
            await clean_once(maker, settings, purge_due)
            purge_due = False
        except Exception as exc:  # the database may be away: try again in a minute
            logger.warning("cleanup failed error=%s", type(exc).__name__)
        minute += 1
        await asyncio.sleep(60)
