import httpx
import pytest
import respx

from app.clients.horilla import HorillaClient
from app.core.config import Settings


@pytest.mark.anyio
@respx.mock
async def test_client_sends_the_users_token():
    route = respx.get("http://horilla.test/api/v1/leave/available-leave/").mock(
        return_value=httpx.Response(200, json={"results": []})
    )
    settings = Settings(
        assistant_shared_secret="x", horilla_base_url="http://horilla.test", _env_file=None
    )
    client = HorillaClient(settings, token="abc")
    assert await client.get("/api/v1/leave/available-leave/") == {"results": []}
    assert route.calls.last.request.headers["Authorization"] == "Bearer abc"
    await client.aclose()


@pytest.fixture
def anyio_backend():
    return "asyncio"
