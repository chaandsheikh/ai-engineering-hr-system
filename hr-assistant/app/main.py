import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.actions.service import Actions
from app.api.routes import actions, chat, conversations, health, policies, voice
from app.clients.horilla import make_http_client
from app.core.config import get_settings
from app.core.logging import RequestIdMiddleware, setup_logging
from app.db import cleanup
from app.db.session import make_engine
from app.llm.provider import make_provider
from app.policies.search import PolicySearch
from app.policies.worker import Worker
from app.services.speech import Transcriber

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = app.dependency_overrides.get(get_settings, get_settings)()
    engine = make_engine(settings)
    app.state.settings = settings
    app.state.horilla = make_http_client(settings)
    app.state.provider = make_provider(settings)  # None without a key: rules only
    app.state.sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    # Phase 6: the action graph and its checkpointer, opened on first use.
    app.state.actions = Actions(settings, app.state.sessionmaker)
    app.state.clock = lambda: datetime.now(UTC)
    app.state.transcriber = Transcriber(settings) if settings.voice_enabled else None
    app.state.policies = PolicySearch(app.state.horilla, app.state.sessionmaker, settings)
    app.state.worker = Worker(
        app.state.sessionmaker, app.state.policies.embeddings, settings.policy_files_dir
    )
    indexing = asyncio.create_task(app.state.worker.run())
    cleaning = asyncio.create_task(cleanup.run(app.state.sessionmaker, settings))
    if settings.policy_preload:
        asyncio.get_running_loop().run_in_executor(None, app.state.policies.load)
    warmup = None
    if app.state.transcriber is not None and settings.whisper_preload:
        # In the background: the service is up (typed chat works) while the model loads.
        warmup = asyncio.create_task(asyncio.to_thread(app.state.transcriber.load))
    yield
    indexing.cancel()
    cleaning.cancel()
    if warmup is not None and not warmup.done():
        logger.info("speech model still loading at shutdown")
    if app.state.provider is not None:
        await app.state.provider.aclose()
    await app.state.actions.close()
    await app.state.horilla.aclose()
    await engine.dispose()


def create_app() -> FastAPI:
    setup_logging()
    # 16 KiB is far above a 2000-character question and stops oversized bodies early.
    app = FastAPI(title="HR Assistant", version="0.2.0", lifespan=lifespan, max_body_size=16_384)
    app.add_middleware(RequestIdMiddleware)
    app.include_router(health.router)
    app.include_router(chat.router)
    app.include_router(conversations.router)
    app.include_router(voice.router)
    app.include_router(policies.router)
    app.include_router(actions.router)
    return app


app = create_app()
