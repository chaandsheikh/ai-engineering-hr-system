"""Policy documents: ingestion, hybrid search and publishing (docs/RAG.md).

LangChain supplies parts only (Document, BaseLoader, Embeddings, BaseRetriever, splitters). Its
tracing would send text to LangSmith, so it is switched off before anything imports it."""

import os

for _name in ("LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING", "LANGCHAIN_TRACING"):
    os.environ[_name] = "false"
