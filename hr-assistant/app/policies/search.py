"""Hybrid search behind one LangChain retriever:

filter (inside the SQL) -> by meaning + by keyword, ten each -> fuse by rank -> rerank ->
keep the best few above the cut-off."""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import ConfigDict

from app.core.identity import CurrentUser
from app.policies import store
from app.policies.models import LocalEmbeddings, Reranker
from app.policies.parse import OFFICES
from app.policies.reader import Reader, read_reader

logger = logging.getLogger(__name__)

CANDIDATES = 10
RRF_K = 60
KEPT = ("section", "title", "path", "page", "doc_key", "document", "version", "suspicious",
        "offices")  # fmt: skip


class SearchUnavailable(Exception):
    """The index or a search model could not be used."""


def fuse(*rankings: list[int], k: int = RRF_K) -> list[int]:
    """Reciprocal rank fusion: each list votes 1 / (k + rank). Ranks, not scores, because the
    two searches score on different scales."""
    votes: dict[int, float] = {}
    for ranking in rankings:
        for rank, id_ in enumerate(ranking, 1):
            votes[id_] = votes.get(id_, 0.0) + 1 / (k + rank)
    return sorted(votes, key=lambda id_: (-votes[id_], id_))


class PolicyRetriever(BaseRetriever):
    """Finds the rules one reader may see today. Made for one question and thrown away."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    sessionmaker: Any
    embeddings: LocalEmbeddings
    reranker: Reranker
    reader: Reader
    top_k: int = 5
    min_score: float = -8.0

    def _get_relevant_documents(self, query: str, *, run_manager) -> list[Document]:
        raise NotImplementedError("use ainvoke")

    async def _aget_relevant_documents(self, query: str, *, run_manager) -> list[Document]:
        vector = await asyncio.to_thread(self.embeddings.embed_query, query)
        async with self.sessionmaker() as session:
            meaning = await store.by_meaning(session, self.reader, vector, CANDIDATES)
            keyword = await store.by_keyword(session, self.reader, query, CANDIDATES)
        rows = {r["id"]: r for r in [*meaning, *keyword]}
        order = fuse([r["id"] for r in meaning], [r["id"] for r in keyword])
        passages = [f"{rows[i]['path']}\n{rows[i]['text']}" for i in order]
        scores = await asyncio.to_thread(self.reranker.scores, query, passages)
        ranked = sorted(zip(order, scores, strict=True), key=lambda pair: -pair[1])
        best = [(i, s) for i, s in ranked if s >= self.min_score][: self.top_k]
        # Asked again at the last moment: a withdrawal while we were ranking counts.
        async with self.sessionmaker() as session:
            allowed = await store.still_visible(session, self.reader, [i for i, _ in best])
        return [_document(rows[i], score) for i, score in best if i in allowed]


def _document(row, score: float) -> Document:
    metadata = {k: row[k] for k in KEPT}
    metadata |= {"document_id": str(row["document_id"]), "score": round(score, 2)}
    metadata["source"] = f"policy://{row['document_id']}/{row['id']}"
    return Document(page_content=row["text"], metadata=metadata, id=str(row["id"]))


@dataclass
class Found:
    documents: list[Document] = field(default_factory=list)
    reader: Reader = field(default_factory=Reader)

    @property
    def office_not_covered(self) -> bool:
        return not self.documents and self.reader.office not in (None, *OFFICES)


class PolicySearch:
    """The search as one signed-in user. Holds the models; nothing about a person is kept."""

    def __init__(self, http: httpx.AsyncClient, sessionmaker, settings):
        cache, threads = settings.policy_model_cache, settings.policy_model_threads
        self.http, self.sessionmaker, self.settings = http, sessionmaker, settings
        self.embeddings = LocalEmbeddings(threads, cache)
        self.reranker = Reranker(threads, cache)

    def load(self) -> None:
        try:
            self.embeddings.load()
            self.reranker.load()
        except Exception as exc:  # tried again on the next question; chat works meanwhile
            logger.warning("policy models not loaded error=%s", type(exc).__name__)

    async def search(self, user: CurrentUser, query: str) -> Found:
        started = time.perf_counter()
        reader = await read_reader(self.http, user)
        facts_ms = (time.perf_counter() - started) * 1000
        retriever = PolicyRetriever(
            sessionmaker=self.sessionmaker,
            embeddings=self.embeddings,
            reranker=self.reranker,
            reader=reader,
            top_k=self.settings.policy_top_k,
            min_score=self.settings.policy_min_score,
        )
        try:
            documents = await retriever.ainvoke(query)
        except Exception as exc:  # the database is down, or a model could not be loaded or run
            logger.warning("policy search failed error=%s", type(exc).__name__)
            raise SearchUnavailable from None
        found = ",".join(
            "{doc_key}:{section}={score}".format(**d.metadata) for d in documents
        )  # fmt: skip
        logger.info(
            "policy search found=%s facts_ms=%d ms=%d",
            found or "-",
            facts_ms,
            (time.perf_counter() - started) * 1000,
        )
        return Found(documents, reader)
