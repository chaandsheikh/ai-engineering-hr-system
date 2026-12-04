import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import create_app

TEST_SECRET = "test-secret"


@pytest.fixture
def client():
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        assistant_shared_secret=TEST_SECRET, _env_file=None
    )
    with TestClient(app) as c:
        yield c
