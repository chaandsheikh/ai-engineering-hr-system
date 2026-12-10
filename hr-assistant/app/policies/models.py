"""The two local models, on the CPU through ONNX: all-MiniLM-L6-v2 turns text into vectors and
ms-marco-MiniLM-L6-v2 scores a question against a passage. No text leaves this process."""

import logging
import threading
import time

import numpy as np
from langchain_core.embeddings import Embeddings

logger = logging.getLogger(__name__)

# Pinned revisions: a changed model would silently change every score.
EMBEDDER = ("sentence-transformers/all-MiniLM-L6-v2", "1110a243fdf4706b3f48f1d95db1a4f5529b4d41")
RERANKER = ("cross-encoder/ms-marco-MiniLM-L6-v2", "233902d25c440f23af6f7d6e94d2946bac0bee0a")
EMBEDDING_MODEL = f"{EMBEDDER[0]}@{EMBEDDER[1][:12]}"  # stored with every document


class _Onnx:
    def __init__(self, source: tuple[str, str], max_tokens: int, threads: int, cache: str | None):
        self.source, self.max_tokens, self.threads, self.cache = source, max_tokens, threads, cache
        self._session = None
        self._lock = threading.Lock()

    def load(self) -> None:
        with self._lock:
            if self._session is not None:
                return
            import onnxruntime
            from tokenizers import Tokenizer

            started = time.perf_counter()
            model, tokenizer = self._file("onnx/model.onnx"), self._file("tokenizer.json")
            self._tokenizer = Tokenizer.from_file(tokenizer)
            self._tokenizer.enable_truncation(self.max_tokens)
            self._tokenizer.enable_padding()
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = self.threads
            # Give memory back instead of keeping the largest batch ever seen.
            options.enable_cpu_mem_arena = False
            self._session = onnxruntime.InferenceSession(
                model, options, providers=["CPUExecutionProvider"]
            )
            self._inputs = {i.name for i in self._session.get_inputs()}
            took = (time.perf_counter() - started) * 1000
            logger.info("model loaded model=%s load_ms=%d", self.source[0], took)

    def _file(self, name: str) -> str:
        from huggingface_hub import hf_hub_download

        where = dict(revision=self.source[1], cache_dir=self.cache)
        try:  # already in the volume: no network needed
            return hf_hub_download(self.source[0], name, local_files_only=True, **where)
        except Exception:
            return hf_hub_download(self.source[0], name, **where)

    def run(self, texts: list) -> tuple[np.ndarray, np.ndarray]:
        self.load()
        encoded = self._tokenizer.encode_batch(texts)
        mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
        feed = {
            "input_ids": np.array([e.ids for e in encoded], dtype=np.int64),
            "attention_mask": mask,
            "token_type_ids": np.array([e.type_ids for e in encoded], dtype=np.int64),
        }
        feed = {k: v for k, v in feed.items() if k in self._inputs}
        return self._session.run(None, feed)[0], mask


class LocalEmbeddings(Embeddings):
    def __init__(self, threads: int = 2, cache: str | None = None):
        self._model = _Onnx(EMBEDDER, 256, threads, cache)

    def load(self) -> None:
        self._model.load()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), 16):
            tokens, mask = self._model.run(texts[i : i + 16])
            weights = mask[..., None].astype(np.float32)
            mean = (tokens * weights).sum(1) / weights.sum(1)
            out += (mean / np.linalg.norm(mean, axis=1, keepdims=True)).tolist()
        return out

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


class Reranker:
    def __init__(self, threads: int = 2, cache: str | None = None):
        self._model = _Onnx(RERANKER, 384, threads, cache)

    def load(self) -> None:
        self._model.load()

    def scores(self, question: str, passages: list[str]) -> list[float]:
        if not passages:
            return []
        logits, _ = self._model.run([(question, p) for p in passages])
        return [float(x) for x in logits[:, 0]]
