"""Publishing, versions and who sees what, against a real (throwaway) PostgreSQL with pgvector and
the real search models. Horilla is mocked; the running stack is not touched."""

import asyncio
import hashlib
from datetime import date

import pytest
import respx
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.models import PolicyAudit, PolicyChunk, PolicyDocument
from app.main import create_app
from app.policies import parse, store, worker
from app.policies.reader import Reader
from app.policies.search import PolicyRetriever
from tests import policy_db as db
from tests.conftest import HORILLA, auth, make_settings
from tests.test_policy_documents import mock_perms, mock_profile

pytestmark = pytest.mark.integration
ALL = ("add_policy", "change_policy", "delete_policy")
QUESTIONS = ("How long is maternity leave?", "annual leave carry over", "suspension",
             "staff discount", "Clearwell phone number")  # fmt: skip


def retriever(maker, reader, **extra):
    values = dict(
        sessionmaker=maker, embeddings=db.EMBEDDINGS, reranker=db.RERANKER, reader=reader,
        min_score=-99,
    )  # fmt: skip
    return PolicyRetriever(**values | extra)


async def seen(maker, reader, question=QUESTIONS[0]) -> set:
    documents = await retriever(maker, reader).ainvoke(question)
    return {(d.metadata["doc_key"], d.metadata["version"]) for d in documents}


def small(text="Maternity leave is 18 weeks."):
    return [parse.Chunk(text, "6 Family > 6.1 Maternity leave", "Maternity leave", "6.1")]


@pytest.fixture(scope="module")
def server():
    with db.database():
        # An older installation: conversations first, and no pgvector yet.
        assert db.alembic("upgrade", "0001").returncode == 0
        db.psql(
            "INSERT INTO conversation VALUES (gen_random_uuid(), 25, now(), now());"
            "INSERT INTO message (conversation_id, role, content, created_at) "
            "SELECT id, 'user', 'kept', now() FROM conversation"
        )
        db.psql("DROP EXTENSION vector")
        refused = db.alembic("upgrade", "head")
        assert refused.returncode != 0 and "enable_pgvector.sql" in refused.stderr
        db.psql((db.ROOT / "db" / "enable_pgvector.sql").read_text())
        done = db.alembic("upgrade", "head")
        assert done.returncode == 0, done.stderr
        yield


@pytest.fixture
def clean(server):
    db.psql("TRUNCATE policy_document, policy_chunk, policy_audit CASCADE")
    return db.sessions()


def test_the_migration_keeps_conversations_and_the_role_stays_small(server):
    assert db.psql("SELECT content FROM message") == "kept"
    roles = "SELECT rolsuper, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname='ai_assistant'"
    assert db.psql(roles) == "f|f|f"
    # Every model column exists with the same nullability; constraints and the generated search
    # column live in the migration only.
    for table in (PolicyDocument, PolicyChunk, PolicyAudit):
        name = table.__tablename__
        found = db.psql(
            "SELECT column_name || ':' || is_nullable FROM information_schema.columns "
            f"WHERE table_name = '{name}'"
        ).split()
        for column in table.__table__.columns:
            assert f"{column.name}:{'YES' if column.nullable else 'NO'}" in found, (name, column)


# --- who sees what ----------------------------------------------------------------------------


@pytest.fixture(scope="module")
def corpus(server):
    db.psql("TRUNCATE policy_document, policy_chunk, policy_audit CASCADE")
    maker = db.sessions()
    db.run(db.load_corpus, maker)
    return maker


@pytest.mark.parametrize("who", sorted(db.READERS))
def test_nobody_ever_sees_an_old_draft_or_forbidden_document(corpus, who):
    reader = db.READERS[who]

    async def check():
        for question in QUESTIONS:
            assert await seen(corpus, reader, question) <= db.allowed_for(reader), question

    db.run(check)


def test_everybody_sees_their_own(corpus):
    async def check():
        assert await seen(corpus, db.READERS["maya"]) == {("NW-HR-POL-001", "3.0")}
        assert await seen(corpus, db.READERS["sam"]) == {("BB-GUIDE", "1.0")}
        assert ("NW-INVESTIGATIONS", "1.0") in await seen(corpus, db.READERS["priya"], "suspension")
        assert await seen(corpus, db.READERS["ravi"]) == set()

    db.run(check)


def test_office_rules_inside_one_document(corpus):
    async def sections(who):
        found = await retriever(corpus, db.READERS[who]).ainvoke("annual leave carry over deadline")
        return {d.metadata["section"] for d in found}

    async def check():
        assert "4.3.2" in await sections("maya") and "4.3.3" not in await sections("maya")
        assert "4.3.3" in await sections("aisha") and "4.3.2" not in await sections("aisha")

    db.run(check)


def test_a_missing_fact_shows_nothing_that_depends_on_it(clean):
    async def check():
        one = db.document("OFFICE", "1", offices=["London"])
        two = db.document("CONTRACT", "1", contract_types=["Part-time"])
        three = db.document("EVERYONE", "1")
        for d in (one, two, three):
            await db.add(clean, d, small())
        everyone = {("EVERYONE", "1")}
        assert await seen(clean, Reader(1)) == everyone
        assert await seen(clean, Reader(1, office="London")) == everyone | {("OFFICE", "1")}
        assert await seen(clean, Reader(1, contract="Part-time")) == everyone | {("CONTRACT", "1")}
        assert await seen(clean, Reader()) == set()
        assert await seen(clean, Reader(4, office="London")) == set()

    db.run(check)


def test_another_embedding_model_is_never_mixed_in(clean):
    async def check():
        d = await db.add(clean, db.document(), small())
        async with clean() as session:
            fresh = await session.get(PolicyDocument, d.id)
            fresh.embedding_model = "another-model"
            await session.commit()
        assert await seen(clean, db.READERS["maya"]) == set()

    db.run(check)


def test_a_document_withdrawn_while_ranking_is_not_returned(clean):
    class Slow:
        def __init__(self, id_):
            self.id_ = id_

        def scores(self, question, passages):
            db.psql(f"UPDATE policy_document SET status='withdrawn' WHERE id='{self.id_}'")
            return [1.0] * len(passages)

    async def check():
        d = await db.add(clean, db.document(), small())
        search = PolicyRetriever.model_construct(
            sessionmaker=clean, embeddings=db.EMBEDDINGS, reranker=Slow(d.id),
            reader=db.READERS["maya"], top_k=5, min_score=-99,
        )  # fmt: skip
        assert await search._aget_relevant_documents("maternity", run_manager=None) == []

    db.run(check)


# --- versions -----------------------------------------------------------------------------------


def test_a_new_version_takes_over_on_its_date_and_an_old_one_never_comes_back(clean, monkeypatch):
    maya = db.READERS["maya"]

    async def on(day):
        monkeypatch.setattr(store, "today", lambda: date.fromisoformat(day))
        return {version for _, version in await seen(clean, maya)}

    async def check():
        monkeypatch.setattr(store, "today", lambda: date(2026, 6, 1))
        await db.add(clean, db.document(version="3.0", start="2026-01-01"), small())
        await db.add(clean, db.document(version="4.0", start="2026-07-01"), small())
        assert await on("2026-06-30") == {"3.0"}
        assert await on("2026-07-01") == {"4.0"}
        # v2.1 also calls itself "Approved, current", and is published last.
        await db.add(clean, db.document(version="2.1", start="2025-01-01"), small())
        assert await on("2026-07-01") == {"4.0"}
        assert await on("2025-06-01") == {"2.1"}
        with pytest.raises(store.Conflict):
            await db.add(clean, db.document(version="4.0", start="2026-08-01"), small())

    db.run(check)


def test_withdrawing_a_future_version_leaves_the_current_one(clean):
    maya = db.READERS["maya"]

    async def check():
        await db.add(clean, db.document(version="3.0"), small())
        future = await db.add(clean, db.document(version="4.0", start="2099-01-01"), small())
        async with clean() as session:
            fresh = await store.get_document(session, 1, future.id)
            await store.withdraw(session, 27, fresh)
        async with clean() as session:
            rows = list(await session.scalars(select(PolicyDocument)))
        assert [d.superseded_from for d in rows if d.version == "3.0"] == [None]
        assert await seen(clean, maya) == {("NW-HR-POL-001", "3.0")}

    db.run(check)


def test_withdrawing_the_current_version_does_not_revive_the_old_one(clean):
    async def check():
        await db.add(clean, db.document(version="2.1", start="2025-01-01"), small())
        new = await db.add(clean, db.document(version="3.0"), small())
        async with clean() as session:
            await store.withdraw(session, 27, await store.get_document(session, 1, new.id))
        assert await seen(clean, db.READERS["maya"]) == set()

    db.run(check)


def test_two_publishers_at_once_leave_one_current_version(clean):
    async def publish(d):
        async with clean() as session:
            fresh = await store.get_document(session, 1, d.id, lock=True)
            await store.publish(session, 27, fresh, db.details_of(fresh))

    async def check():
        a, b = db.document(version="5"), db.document(version="6", start="2026-02-01")
        for d in (a, b):
            await db.add(clean, d, small(), publish=False)
        await asyncio.gather(publish(a), publish(b))
        assert await seen(clean, db.READERS["maya"]) == {("NW-HR-POL-001", "6")}

    db.run(check)


def test_a_failed_reindex_keeps_the_old_chunks(clean):
    async def check():
        d = await db.add(clean, db.document(), small())
        bad = db.rows_for(small())[0] | {"embedding": [1.0, 2.0]}
        async with clean() as session:
            with pytest.raises(Exception):  # noqa: B017
                await store.replace_chunks(session, d.id, [bad], {})
        assert await seen(clean, db.READERS["maya"]) == {("NW-HR-POL-001", "3.0")}

    db.run(check)


# --- the endpoints ------------------------------------------------------------------------------


@pytest.fixture
def api(clean, tmp_path):
    with respx.mock(base_url=HORILLA, assert_all_called=False) as horilla:
        home = {"employee": {"id": 25, "name": "Elena"}, "capabilities": {}}
        horilla.get("/api/v1/mobile/home/").respond(200, json=home)
        mock_profile(horilla)
        mock_perms(horilla, *ALL)
        app = create_app()
        settings = make_settings(assistant_database_url=db.URL, policy_files_dir=str(tmp_path))
        app.dependency_overrides[get_settings] = lambda: settings
        loop = {"loop_factory": asyncio.SelectorEventLoop}
        with TestClient(app, backend_options=loop, headers=auth()) as client:
            client.horilla, client.files, client.maker = horilla, tmp_path, clean
            yield client


def finished(api, id_):
    for _ in range(300):
        d = api.get(f"/v1/policies/{id_}").json()
        if d["status"] != "processing" and not d["reindex"]:
            return d
        import time

        time.sleep(0.1)
    raise AssertionError("still processing")


DETAILS = {"doc_key": "NW-HR-POL-001", "title": "Handbook", "version": "3.0", "company_id": 1,
           "effective_from": "2026-01-01", "offices": ["London", "Berlin"], "audience": "all"}  # fmt: skip


def handbook():
    return (db.DOCS / "handbook_v3.0.md").read_bytes()


def upload(api, data=None, name="h.md"):
    r = api.post(f"/v1/policies?filename={name}", content=data or handbook())
    assert r.status_code == 200, r.text
    return r.json()


def visible(api, question="How long is maternity leave?"):
    return db.run(seen, api.maker, db.READERS["maya"], question)


def test_the_whole_life_of_a_document(api):
    first = upload(api)
    assert first["status"] == "processing" and first["already_uploaded"] is False
    d = finished(api, first["id"])
    assert d["status"] == "ready" and d["suggested"]["version"] == "3.0"
    assert visible(api) == set()  # nothing before Publish

    again = upload(api)
    assert again["already_uploaded"] is True and again["id"] == d["id"]

    path = f"/v1/policies/{d['id']}"
    assert api.post(f"{path}/publish", json=DETAILS).json()["status"] == "published"
    assert visible(api) == {("NW-HR-POL-001", "3.0")}
    assert api.post(f"{path}/publish", json=DETAILS).status_code == 409

    assert api.post(f"{path}/reindex").status_code == 200
    assert finished(api, d["id"])["status"] == "published"
    assert visible(api) == {("NW-HR-POL-001", "3.0")}

    assert api.post(f"{path}/withdraw").json()["status"] == "withdrawn"
    assert visible(api) == set()

    assert len(list(api.files.iterdir())) == 1
    assert api.delete(path).json() == {"deleted": True}
    assert list(api.files.iterdir()) == []
    assert api.get(path).status_code == 404

    async def leftovers():
        async with api.maker() as session:
            chunks = await session.scalar(select(func.count()).select_from(PolicyChunk))
            actions = list(await session.scalars(select(PolicyAudit.action).order_by("id")))
        return chunks, actions

    chunks, actions = db.run(leftovers)
    assert chunks == 0
    assert actions == ["uploaded", "published", "reindexed", "withdrawn", "deleted"]


@pytest.mark.parametrize(
    "wrong",
    [{"company_id": 4}, {"offices": ["Paris"]}, {"audience": "managers"}, {"version": ""},
     {"effective_to": "2020-01-01"}, {"employee_id": 1}, {"doc_key": "../x"}],
)  # fmt: skip
def test_bad_or_forged_details_publish_nothing(api, wrong):
    d = finished(api, upload(api)["id"])
    r = api.post(f"/v1/policies/{d['id']}/publish", json=DETAILS | wrong)
    assert r.status_code in (403, 422)
    assert visible(api) == set()


def test_another_companys_document_does_not_exist(api):
    d = finished(api, upload(api)["id"])
    mock_profile(api.horilla, company=4, name="Bluebird Grocers", office="Leeds")
    path = f"/v1/policies/{d['id']}"
    for method, url in (("GET", path), ("DELETE", path), ("POST", f"{path}/reindex"),
                        ("POST", f"{path}/withdraw")):  # fmt: skip
        assert api.request(method, url).status_code == 404
    assert api.post(f"{path}/publish", json=DETAILS | {"company_id": 4}).status_code == 404
    assert api.get("/v1/policies").json()["documents"] == []


def test_losing_the_permission_stops_the_next_request(api):
    assert api.get("/v1/policies").status_code == 200
    mock_perms(api.horilla)
    assert api.get("/v1/policies").status_code == 403


def test_a_file_with_no_text_fails_with_a_reason(api):
    d = finished(api, upload(api, b"# ..\n\n--\n")["id"])
    assert d["status"] == "failed" and "No readable text" in d["failure"]


def test_unfinished_work_resumes_after_a_restart_or_is_marked_failed(clean, tmp_path):
    async def check():
        resumed = db.document()
        tried = db.document("OTHER")
        for d, attempts in ((resumed, 1), (tried, worker.MAX_ATTEMPTS)):
            d.status, d.attempts = "processing", attempts
            d.sha256 = hashlib.sha256(d.doc_key.encode()).hexdigest()
            worker.file_path(str(tmp_path), d).write_bytes(handbook())
        async with clean() as session:
            session.add_all([resumed, tried])
            await session.commit()
        (tmp_path / "orphan.md").write_text("left behind by a crash")
        w = worker.Worker(clean, db.EMBEDDINGS, str(tmp_path))
        await w._sweep()
        while await w.process_next():
            pass
        async with clean() as session:
            statuses = {d.doc_key: d.status for d in await session.scalars(select(PolicyDocument))}
        assert statuses == {"NW-HR-POL-001": "ready", "OTHER": "failed"}
        assert not (tmp_path / "orphan.md").exists()

    db.run(check)
