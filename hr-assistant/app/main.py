from fastapi import FastAPI

from app.api.routes import chat, health
from app.core.logging import RequestIdMiddleware, setup_logging


def create_app() -> FastAPI:
    setup_logging()
    app = FastAPI(title="HR Assistant", version="0.1.0")
    app.add_middleware(RequestIdMiddleware)
    app.include_router(health.router)
    app.include_router(chat.router)
    return app


app = create_app()
