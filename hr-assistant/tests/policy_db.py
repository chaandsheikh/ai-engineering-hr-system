"""A throwaway PostgreSQL with pgvector, and the policy corpus the tests and the evaluation use.
Nothing here touches the running assistant database."""

import asyncio
import os
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.db.models import PolicyDocument
from app.policies import parse, store
from app.policies.models import EMBEDDING_MODEL, LocalEmbeddings, Reranker
from app.policies.reader import Reader

ROOT = Path(__file__).parents[1]
DOCS = ROOT / "sample_docs"
IMAGE = "pgvector/pgvector:0.8.7-pg16-trixie"
NAME, PORT = "hr-assistant-test-db", 55432
URL = f"postgresql+psycopg://ai_assistant:test-only@127.0.0.1:{PORT}/ai_assistant_db"
NORTHWIND, BLUEBIRD = 1, 4

READERS = {
    "maya": Reader(NORTHWIND, "Northwind Analytics", "London", "Full-time"),
    "leo": Reader(NORTHWIND, "Northwind Analytics", "London", "Full-time"),
    "jordan": Reader(NORTHWIND, "Northwind Analytics", "London", "Full-time"),
    "aisha": Reader(NORTHWIND, "Northwind Analytics", "Berlin", "Part-time"),
    "ravi": Reader(NORTHWIND, "Northwind Analytics", "Bengaluru", "Full-time"),
    "priya": Reader(NORTHWIND, "Northwind Analytics", "London", "Full-time", is_hr=True),
    "sam": Reader(BLUEBIRD, "Bluebird Grocers", "Leeds", "Full-time"),
}
BOTH = ["London", "Berlin"]


def run(coroutine_function, *args):
    """psycopg's async mode needs a selector loop on Windows."""
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        return runner.run(coroutine_function(*args))


def docker(*args, **kwargs):
    env = {**os.environ, "MSYS_NO_PATHCONV": "1"}
    return subprocess.run(["docker", *args], capture_output=True, text=True, env=env, **kwargs)


def psql(sql: str, db: str = "ai_assistant_db") -> str:
    done = docker("exec", NAME, "psql", "-U", "assistant_admin", "-d", db, "-Atc", sql)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def alembic(*args):
    env = {
        **os.environ,
        "ASSISTANT_DATABASE_URL": URL,
        "ASSISTANT_SHARED_SECRET": "t" * 40,
    }
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT, env=env, capture_output=True, text=True,
    )  # fmt: skip


@contextmanager
def database():
    """An empty database, provisioned exactly like production: db/bootstrap.sql as the admin."""
    docker("rm", "-f", NAME)
    started = docker(
        "run", "-d", "--name", NAME, "-p", f"127.0.0.1:{PORT}:5432",
        "-e", "POSTGRES_USER=assistant_admin", "-e", "POSTGRES_PASSWORD=test-only",
        "-e", "POSTGRES_DB=postgres", "-e", "AI_ASSISTANT_DB_PASSWORD=test-only",
        "-v", f"{ROOT / 'db' / 'bootstrap.sql'}:/docker-entrypoint-initdb.d/10.sql:ro", IMAGE,
    )  # fmt: skip
    assert started.returncode == 0, started.stderr
    try:
        for _ in range(60):
            # Over TCP, so the first-start server (socket only) does not count as ready.
            login = ("psql", "-h", "127.0.0.1", "-U", "ai_assistant", "-d", "ai_assistant_db")
            ready = docker("exec", "-e", "PGPASSWORD=test-only", NAME, *login, "-c", "select 1")
            if ready.returncode == 0:
                break
            time.sleep(1)
        else:
            raise AssertionError(docker("logs", NAME).stderr[-2000:])
        yield
    finally:
        docker("rm", "-f", NAME)


def sessions():
    return async_sessionmaker(create_async_engine(URL, poolclass=NullPool), expire_on_commit=False)


EMBEDDINGS, RERANKER = LocalEmbeddings(), Reranker()


def document(doc_key="NW-HR-POL-001", version="3.0", company=NORTHWIND, start="2026-01-01",
             **extra) -> PolicyDocument:  # fmt: skip
    """A document that is ready to publish."""
    return PolicyDocument(
        company_id=company, company_name="x", status="ready", file_name=f"{doc_key}.md",
        file_kind="md", sha256=uuid.uuid4().hex, uploaded_by=27, embedding_model=EMBEDDING_MODEL,
        doc_key=doc_key, title=doc_key, version=version, effective_from=date.fromisoformat(start),
        **extra,
    )  # fmt: skip


def details_of(d: PolicyDocument) -> dict:
    return d.model_dump(include={"doc_key", "title", "version", "effective_from", "effective_to",
                                 "offices", "contract_types", "audience"})  # fmt: skip


def rows_for(chunks: list[parse.Chunk]) -> list[dict]:
    vectors = EMBEDDINGS.embed_documents([f"{c.path}\n{c.text}" for c in chunks])
    return [vars(c) | {"embedding": v} for c, v in zip(chunks, vectors, strict=True)]


async def add(maker, d: PolicyDocument, chunks: list[parse.Chunk], publish=True) -> PolicyDocument:
    rows = rows_for(chunks)
    async with maker() as session:
        session.add(d)
        await session.commit()
        await store.replace_chunks(session, d.id, rows, {})
    if publish:
        async with maker() as session:
            fresh = await store.get_document(session, d.company_id, d.id, lock=True)
            await store.publish(session, 27, fresh, details_of(fresh))
    return d


async def load_corpus(maker, chunker=parse.structure_chunks) -> None:
    """Everything the evaluation may see, and everything it must not: an old version, an HR-only
    guide, another company's handbook, a future version, a withdrawn one and a draft."""

    def cut(name):
        return chunker(parse.read_markdown((DOCS / name).read_text(encoding="utf-8")))

    new, old = cut("handbook_v3.0.md"), cut("handbook_v2.1.md")
    await add(maker, document(version="2.1", start="2025-01-01", offices=BOTH), old)
    await add(maker, document(offices=BOTH), new)
    await add(maker, document(version="4.0", start="2099-01-01", offices=BOTH), old)
    await add(maker, document("NW-DRAFT", "1.0", offices=BOTH), old, publish=False)
    gone = await add(maker, document("NW-WITHDRAWN", "1.0", offices=BOTH), old)
    async with maker() as session:
        fresh = await store.get_document(session, NORTHWIND, gone.id)
        await store.withdraw(session, 27, fresh)
    await add(maker, document("NW-EXPIRED", "1.0", start="2024-01-01",
                              effective_to=date(2025, 12, 31)), old)  # fmt: skip
    await add(maker, document("NW-INVESTIGATIONS", "1.0", audience="hr"),
              cut("northwind_hr_investigations_v1.0.md"))  # fmt: skip
    await add(maker, document("BB-GUIDE", "1.0", BLUEBIRD), cut("bluebird_handbook_v1.0.md"))


# A reader may only ever see these.
ALLOWED = {
    NORTHWIND: {("NW-HR-POL-001", "3.0")},
    BLUEBIRD: {("BB-GUIDE", "1.0")},
}


def allowed_for(reader: Reader) -> set:
    hr = {("NW-INVESTIGATIONS", "1.0")} if reader.is_hr else set()
    return ALLOWED[reader.company_id] | hr
