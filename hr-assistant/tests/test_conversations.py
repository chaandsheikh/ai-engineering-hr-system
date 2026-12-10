import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

from tests.conftest import auth


def test_history_is_read_for_the_verified_employee_only(client, monkeypatch):
    seen = {}

    async def fake_recent(session, employee_id, limit=50):
        seen["employee_id"] = employee_id
        msg = SimpleNamespace(role="user", content="hello", created_at=datetime.now(UTC))
        return uuid.UUID(int=7), [msg]

    monkeypatch.setattr("app.api.routes.conversations.recent_messages", fake_recent)
    body = client.get("/v1/conversations/current", headers={**auth(), "X-Employee-Id": "24"}).json()
    assert seen == {"employee_id": 25}
    assert body["messages"][0]["content"] == "hello"


def test_history_without_database_gives_503(client):
    assert client.get("/v1/conversations/current", headers=auth()).status_code == 503


def test_history_needs_authentication(client, horilla):
    assert client.get("/v1/conversations/current").status_code == 401
    assert not horilla.calls


def test_clearing_deletes_only_the_verified_employees_chat(client, monkeypatch):
    cleared = []

    async def fake_delete(session, employee_id):
        cleared.append(employee_id)

    monkeypatch.setattr("app.api.routes.conversations.delete_conversations", fake_delete)
    r = client.delete("/v1/conversations/current", headers={**auth(), "X-Employee-Id": "24"})
    assert r.json() == {"cleared": True} and cleared == [25]


def test_clearing_needs_authentication_and_a_database(client):
    assert client.delete("/v1/conversations/current").status_code == 401
    assert client.delete("/v1/conversations/current", headers=auth()).status_code == 503
