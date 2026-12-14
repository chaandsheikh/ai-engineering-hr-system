import httpx
import pytest
import respx

from app.clients.horilla import (
    NotAllowed,
    NotFound,
    NotSignedIn,
    Unavailable,
    get_all,
    get_json,
    make_http_client,
)
from tests.conftest import HORILLA, make_settings, page


@pytest.fixture
async def http():
    client = make_http_client(make_settings())
    yield client
    await client.aclose()


@pytest.mark.anyio
@respx.mock(base_url=HORILLA)
async def test_request_carries_user_token_and_host_header(respx_mock, http):
    route = respx_mock.get("/api/v1/leave/available-leave/").mock(
        return_value=httpx.Response(200, json=page([]))
    )
    assert await get_json(http, "/api/v1/leave/available-leave/", "abc") == page([])
    sent = route.calls.last.request
    assert sent.headers["Authorization"] == "Bearer abc"
    assert sent.headers["Host"] == "localhost:8000"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (401, {"detail": "x", "code": "token_not_valid"}, NotSignedIn),
        (401, {"message": "No permission"}, NotAllowed),  # Horilla's "no permission" on some views
        (403, {"detail": "You do not have permission"}, NotAllowed),
        (404, {"error": "Employee does not exist"}, NotFound),
        (500, None, Unavailable),
        (302, None, Unavailable),
    ],
)
@respx.mock(base_url=HORILLA)
async def test_error_mapping(respx_mock, http, status, body, error):
    respx_mock.get("/x").mock(
        return_value=httpx.Response(status, json=body) if body else httpx.Response(status)
    )
    with pytest.raises(error):
        await get_json(http, "/x", "t")


@pytest.mark.anyio
@respx.mock(base_url=HORILLA)
async def test_timeout_and_connection_failure_are_unavailable(respx_mock, http):
    respx_mock.get("/slow").mock(side_effect=httpx.ReadTimeout("slow"))
    respx_mock.get("/down").mock(side_effect=httpx.ConnectError("down"))
    for path in ("/slow", "/down"):
        with pytest.raises(Unavailable):
            await get_json(http, path, "t")


@pytest.mark.anyio
@respx.mock(base_url=HORILLA)
async def test_invalid_json_is_unavailable(respx_mock, http):
    respx_mock.get("/html").mock(return_value=httpx.Response(200, text="<html>login</html>"))
    with pytest.raises(Unavailable):
        await get_json(http, "/html", "t")


@pytest.mark.anyio
@respx.mock(base_url=HORILLA)
async def test_pagination_uses_page_numbers(respx_mock, http):
    respx_mock.get("/list", params={"page": "1"}).mock(
        return_value=httpx.Response(
            200, json={"next": "http://localhost:8000/list?page=2", "results": [1, 2]}
        )
    )
    respx_mock.get("/list", params={"page": "2"}).mock(
        return_value=httpx.Response(200, json={"next": None, "results": [3]})
    )
    assert await get_all(http, "/list", "t") == [1, 2, 3]


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
@respx.mock(base_url=HORILLA)
async def test_a_read_is_asked_once_more_when_horilla_drops_a_kept_alive_connection(
    respx_mock, http
):
    route = respx_mock.get("/api/v1/leave/user-request/").mock(
        side_effect=[httpx.RemoteProtocolError("Server disconnected"), httpx.Response(200, json={})]
    )
    assert await get_json(http, "/api/v1/leave/user-request/", "abc") == {}
    assert route.call_count == 2


@pytest.mark.anyio
@respx.mock(base_url=HORILLA)
async def test_a_read_dropped_twice_is_unavailable(respx_mock, http):
    respx_mock.get("/api/v1/leave/user-request/").mock(
        side_effect=httpx.RemoteProtocolError("Server disconnected")
    )
    with pytest.raises(Unavailable):
        await get_json(http, "/api/v1/leave/user-request/", "abc")


@pytest.mark.anyio
@respx.mock(base_url=HORILLA)
async def test_a_write_is_never_sent_twice_by_the_client(respx_mock, http):
    from app.clients.horilla import write

    route = respx_mock.post("/api/v1/leave/user-request/").mock(
        side_effect=httpx.RemoteProtocolError("Server disconnected")
    )
    with pytest.raises(Unavailable):
        await write(http, "POST", "/api/v1/leave/user-request/", "abc", {})
    assert route.call_count == 1
