"""Every live test starts a new chat: they all speak as the same few people, and what one test
said must not help or confuse the next."""

import pytest

from tests.integration.helpers import ASSISTANT_ADMIN, psql

LIVE = ("_live.py", "test_resilience.py")


@pytest.fixture(autouse=True)
def a_new_chat(request):
    if request.path.name.endswith(LIVE):
        psql(
            ASSISTANT_ADMIN,
            "ai_assistant_db",
            "update chat_memory set last_active = now() - interval '1 day'",
        )
    yield
