from tests.conftest import TEST_SECRET


def test_chat_needs_the_shared_secret(client):
    response = client.post("/v1/chat", json={"message": "hi"})
    assert response.status_code == 401


def test_chat_returns_a_fixed_reply(client):
    response = client.post(
        "/v1/chat", json={"message": "hi"}, headers={"X-Assistant-Secret": TEST_SECRET}
    )
    assert response.status_code == 200
    assert response.json()["intent"] == "unknown"
