"""Processes uploaded documents in the background, one at a time. The queue is the database:
whatever was unfinished at a restart is picked up again, or marked failed after three tries."""

import asyncio
import json
import logging
import subprocess
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.db.models import PolicyDocument
from app.policies import store
from app.policies.models import LocalEmbeddings

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
PARSE_TIMEOUT = 600
RETRY_SECONDS = 30


class ParseFailed(Exception):
    """The message is shown to the publisher."""


def file_path(folder: str, document: PolicyDocument) -> Path:
    return Path(folder) / f"{document.id}.{document.file_kind}"


def parse_in_subprocess(path: Path, kind: str, file_name: str) -> dict:
    """A crash, a huge file or an endless loop in a parser ends with that process."""
    command = [sys.executable, "-m", "app.policies.parse", str(path), kind, file_name]
    try:
        done = subprocess.run(
            command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=PARSE_TIMEOUT
        )
    except subprocess.TimeoutExpired:
        raise ParseFailed("Reading this file took too long.") from None
    try:
        result = json.loads(done.stdout)
    except ValueError:
        raise ParseFailed("This file could not be read.") from None
    if "error" in result:
        raise ParseFailed(result["error"])
    return result


class Worker:
    def __init__(self, sessionmaker, embeddings: LocalEmbeddings, folder: str):
        self.sessionmaker, self.embeddings, self.folder = sessionmaker, embeddings, folder
        self.wake = asyncio.Event()

    async def run(self) -> None:
        swept = False
        while True:
            self.wake.clear()
            try:
                if not swept:
                    await self._sweep()
                    swept = True
                while await self.process_next():
                    pass
                await self.wake.wait()
            except (SQLAlchemyError, OSError) as exc:
                logger.warning("policy worker waiting error=%s", type(exc).__name__)
                await asyncio.sleep(RETRY_SECONDS)

    async def _sweep(self) -> None:
        """Remove files whose document is gone (a crash between the two deletes)."""
        files = list(Path(self.folder).glob("*.*"))  # before the query: never a newer upload
        async with self.sessionmaker() as session:
            known = {str(i) for i in await session.scalars(select(PolicyDocument.id))}
        for path in files:
            if path.stem not in known:
                path.unlink(missing_ok=True)

    async def process_next(self) -> bool:
        async with self.sessionmaker() as session:
            document = await store.next_to_process(session)
            if document is None:
                return False
            if document.attempts >= MAX_ATTEMPTS:
                await self._fail(session, document, "Processing was interrupted too many times.")
                return True
            document.attempts += 1
            await session.commit()
        try:
            rows, values = await self._index(document)
        except Exception as exc:
            logger.warning("policy failed id=%s error=%s", document.id, type(exc).__name__)
            reason = str(exc) if isinstance(exc, ParseFailed) else "Indexing this file failed."
            async with self.sessionmaker() as session:
                fresh = await session.get(PolicyDocument, document.id)
                if fresh is not None:
                    await self._fail(session, fresh, reason)
            return True
        async with self.sessionmaker() as session:
            await store.replace_chunks(session, document.id, rows, values)
        logger.info("policy indexed id=%s chunks=%d", document.id, len(rows))
        return True

    async def _index(self, document: PolicyDocument) -> tuple[list[dict], dict]:
        path = file_path(self.folder, document)
        if not path.exists():
            raise ParseFailed("The stored file is missing. Please upload it again.")
        parsed = await asyncio.to_thread(
            parse_in_subprocess, path, document.file_kind, document.file_name
        )
        rows = parsed["chunks"]
        texts = [f"{row['path']}\n{row['text']}" for row in rows]
        vectors = await asyncio.to_thread(self.embeddings.embed_documents, texts)
        for row, vector in zip(rows, vectors, strict=True):
            row["embedding"] = vector
        return rows, {"warnings": parsed["warnings"], "suggested": parsed["suggested"]}

    async def _fail(self, session, document: PolicyDocument, reason: str) -> None:
        """A failed reindex keeps the chunks that were already there."""
        if document.status == "processing":
            document.status = "failed"
        document.reindex, document.attempts, document.failure = False, 0, reason
        await session.commit()
