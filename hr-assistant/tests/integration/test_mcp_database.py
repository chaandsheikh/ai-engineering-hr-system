"""Phase 7: the MCP sign-in store on a real (throwaway) PostgreSQL, after migration 0005.

What the memory store promises, the SQL store keeps: a code and a sign-in request work once even
when two callers race; tokens are stored hashed and the Horilla token encrypted; revoke and
logout end access; the migration goes down and up again cleanly."""

import asyncio
import time

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.mcp.store import AuditLine, Sealer, Session, SqlStore, digest
from tests import policy_db as db

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def store():
    with db.database():
        done = db.alembic("upgrade", "head")
        assert done.returncode == 0, done.stderr
        yield lambda: SqlStore(create_async_engine(db.URL, poolclass=NullPool), Sealer("t" * 40))


def maya(expires_in=600, resource="http://localhost:8200/mcp"):
    return Session("client-1", 25, "Maya Collins", "employee", "maya-horilla-token", resource,
                   ["hr.leave.read"], time.time() + expires_in)  # fmt: skip


def test_codes_and_requests_work_once_even_when_two_callers_race(store):
    async def go():
        s = store()
        await s.save_code(digest("code"), {"employee_id": 25}, time.time() + 60)
        await s.save_pending("req", {"client_id": "c"}, time.time() + 60)
        codes = await asyncio.gather(*[s.take_code(digest("code")) for _ in range(5)])
        reqs = await asyncio.gather(*[s.take_pending("req") for _ in range(5)])
        return codes, reqs

    codes, reqs = db.run(go)
    assert sum(c is not None for c in codes) == 1
    assert sum(r is not None for r in reqs) == 1


def test_tokens_are_hashed_the_horilla_token_encrypted_and_revoke_and_logout_end_access(store):
    async def go():
        s = store()
        await s.save_token(digest("a"), maya())
        await s.save_token(digest("b"), maya())
        await s.save_token(digest("old"), maya(expires_in=-1))
        found = await s.get_token(digest("a"))
        expired = await s.get_token(digest("old"))
        await s.revoke_token(digest("a"))
        after_revoke = await s.get_token(digest("a")), await s.get_token(digest("b"))
        count = await s.revoke_employee(25)
        after_logout = await s.get_token(digest("b"))
        await s.purge()
        return found, expired, after_revoke, count, after_logout

    found, expired, after_revoke, count, after_logout = db.run(go)
    assert found.horilla_token == "maya-horilla-token" and found.employee_id == 25
    assert expired is None
    assert after_revoke[0] is None and after_revoke[1] is not None
    assert count == 1 and after_logout is None
    stored = db.psql("select token_hash || data from mcp_token")
    assert "maya-horilla-token" not in stored and "Maya" not in stored
    assert (
        db.psql("select count(*) from mcp_token where expires_at < extract(epoch from now())")
        == "0"
    )


def test_the_audit_has_who_which_tool_when_and_the_outcome_only(store):
    async def go():
        s = store()
        from datetime import UTC, datetime

        await s.add_audit(AuditLine(datetime.now(UTC), 25, "Maya Collins", "client-1",
                                    "get_leave_balance", "ok", 12))  # fmt: skip
        return await s.recent_audit(5)

    lines = db.run(go)
    assert lines[-1].text() == "Maya Collins / get_leave_balance / ok"
    columns = db.psql(
        "select string_agg(column_name, ',' order by ordinal_position) "
        "from information_schema.columns where table_name = 'mcp_audit'"
    )
    assert columns == "id,at,employee_id,user_name,client_id,tool,outcome,ms"


def test_the_migration_goes_down_and_up_again(store):
    assert db.alembic("downgrade", "0004").returncode == 0
    assert (
        db.psql("select count(*) from information_schema.tables where table_name like 'mcp_%'")
        == "0"
    )
    assert db.alembic("upgrade", "head").returncode == 0
    assert (
        db.psql("select count(*) from information_schema.tables where table_name like 'mcp_%'")
        == "5"
    )
