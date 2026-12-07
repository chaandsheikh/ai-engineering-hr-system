import httpx

from tests.conftest import TEST_SECRET, auth


def test_missing_secret_is_rejected_before_horilla_is_called(client, horilla):
    response = client.post("/v1/chat", json={"message": "hi"}, headers={"X-Horilla-Token": "t"})
    assert response.status_code == 401
    assert not horilla.calls


def test_wrong_secret_is_rejected(client, horilla):
    response = client.post(
        "/v1/chat",
        json={"message": "hi"},
        headers={"X-Assistant-Secret": "w" * 40, "X-Horilla-Token": "t"},
    )
    assert response.status_code == 401
    assert not horilla.calls


def test_missing_token_is_rejected(client, horilla):
    response = client.post(
        "/v1/chat", json={"message": "hi"}, headers={"X-Assistant-Secret": TEST_SECRET}
    )
    assert response.status_code == 401
    assert not horilla.calls


def test_invalid_or_expired_token_is_rejected(client, horilla):
    horilla.get("/api/v1/mobile/home/").mock(
        return_value=httpx.Response(
            401, json={"detail": "Given token not valid", "code": "token_not_valid"}
        )
    )
    response = client.post("/v1/chat", json={"message": "hi"}, headers=auth("expired"))
    assert response.status_code == 401
    assert response.json() == {"detail": "Please sign in to Horilla again."}


def test_identity_comes_from_horilla_with_the_forwarded_token(client, horilla):
    response = client.post("/v1/chat", json={"message": "hello"}, headers=auth("maya-token"))
    assert response.status_code == 200
    assert response.json()["reply"].startswith("Hello Maya!")
    request = horilla.calls.last.request
    assert request.headers["Authorization"] == "Bearer maya-token"
    assert request.headers["Host"] == "localhost:8000"


def test_forged_identity_headers_and_body_fields_are_ignored_or_refused(client, horilla):
    headers = {**auth(), "X-Employee-Id": "24", "X-Role": "hrexec", "X-User": "jordan"}
    assert (
        client.post("/v1/chat", json={"message": "hello"}, headers=headers)
        .json()["reply"]
        .startswith("Hello Maya!")
    )
    forged = client.post(
        "/v1/chat", json={"message": "hello", "employee_id": 24, "role": "hrexec"}, headers=auth()
    )
    assert forged.status_code == 422


def test_horilla_down_during_identity_check_gives_503(client, horilla):
    horilla.get("/api/v1/mobile/home/").mock(side_effect=httpx.ConnectError("down"))
    response = client.post("/v1/chat", json={"message": "hi"}, headers=auth())
    assert response.status_code == 503


def test_unreadable_identity_answer_gives_503(client, horilla):
    horilla.get("/api/v1/mobile/home/").mock(
        return_value=httpx.Response(200, json={"unexpected": True})
    )
    assert client.post("/v1/chat", json={"message": "hi"}, headers=auth()).status_code == 503
