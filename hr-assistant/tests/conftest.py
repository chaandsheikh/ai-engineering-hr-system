import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import create_app

TEST_SECRET = "s" * 40
HORILLA = "http://horilla.test"
TOKEN = "maya-token"
# Nothing listens on port 1: storage fails fast, like a database that is down.
DOWN_DB = "postgresql+psycopg://ai_assistant:x@127.0.0.1:1/ai_assistant_db"

MAYA_HOME = {
    "employee": {"id": 25, "name": "Maya Collins"},
    "capabilities": {"role": "employee", "permissions": {"approve_leave": False}},
}


def make_settings(**overrides) -> Settings:
    values = dict(
        assistant_shared_secret=TEST_SECRET,
        assistant_database_url=DOWN_DB,
        horilla_base_url=HORILLA,
        horilla_host_header="localhost:8000",
        # Unit tests never call Claude, even if ANTHROPIC_API_KEY is set in the shell.
        anthropic_api_key=None,
        whisper_preload=False,
        _env_file=None,
    )
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
def horilla():
    with respx.mock(base_url=HORILLA, assert_all_called=False) as mock:
        mock.get("/api/v1/mobile/home/").mock(return_value=httpx.Response(200, json=MAYA_HOME))
        yield mock


@pytest.fixture
def client(horilla):
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: make_settings()
    with TestClient(app) as c:
        yield c


def auth(token: str = TOKEN) -> dict:
    return {"X-Assistant-Secret": TEST_SECRET, "X-Horilla-Token": token}


def page(results: list) -> dict:
    return {"count": len(results), "next": None, "previous": None, "results": results}
