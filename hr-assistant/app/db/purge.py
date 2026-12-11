"""Delete messages older than RETENTION_DAYS (default 30). The app does this by itself, every
hour (app/db/cleanup.py); this does it by hand:
docker compose exec hr-assistant python -m app.db.purge"""

import asyncio

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.db.repository import purge_older_than
from app.db.session import make_engine


async def main() -> None:
    settings = get_settings()
    engine = make_engine(settings)
    async with async_sessionmaker(engine)() as session:
        removed = await purge_older_than(session, settings.retention_days)
    await engine.dispose()
    print(f"removed {removed} messages older than {settings.retention_days} days")


if __name__ == "__main__":
    asyncio.run(main())
