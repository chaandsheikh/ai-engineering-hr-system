"""LangGraph's Postgres checkpointer, in ai_assistant_db only (never Horilla's database). Each
pause of an action is saved here, so a restart of the assistant loses nothing."""

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.core.config import Settings


def plain_url(settings: Settings) -> str:
    """psycopg wants postgresql://, SQLAlchemy postgresql+psycopg://; same database either way."""
    url = settings.assistant_database_url.get_secret_value()
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


def make_pool(settings: Settings) -> AsyncConnectionPool:
    # Two connections: with the app's five, well under the role's limit of ten.
    return AsyncConnectionPool(
        plain_url(settings),
        min_size=1,
        max_size=2,
        open=False,
        timeout=5,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "connect_timeout": 3,
        },
    )
