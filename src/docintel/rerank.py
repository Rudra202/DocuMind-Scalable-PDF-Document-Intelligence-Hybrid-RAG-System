"""Optional second-stage reranking (B9) with a small local cross-encoder.

Hybrid retrieval (full-text + vector, RRF) produces candidates; a cross-encoder reads the query
together with each candidate chunk's text and scores their relevance; the top candidates are
reordered by that score. Runs on CPU via fastembed's ONNX `TextCrossEncoder` (already a dependency),
from the local model cache only when DOCINTEL_LOCAL_ONLY=true. Off by default
(DOCINTEL_SEARCH_RERANK); if the model cannot be loaded, search falls back to the RRF order.

Default model: Xenova/ms-marco-MiniLM-L-6-v2 (Apache-2.0, ~80 MB, MS MARCO passage ranking).
"""

import logging
import threading
from collections.abc import Sequence
from typing import Protocol

log = logging.getLogger(__name__)


class RerankerUnavailable(RuntimeError):
    """The reranking model could not be loaded (e.g. not in models/ in local-only mode)."""


class Reranker(Protocol):
    model_name: str

    def score(self, query: str, texts: Sequence[str]) -> list[float]: ...


class FastEmbedReranker:
    def __init__(self, model_name: str, cache_dir, local_files_only: bool = True,
                 threads: int | None = None, batch_size: int = 16) -> None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.model_name, self.batch_size = model_name, batch_size
        self._model = TextCrossEncoder(model_name=model_name, cache_dir=str(cache_dir),
                                       local_files_only=local_files_only, threads=threads)

    def score(self, query: str, texts: Sequence[str]) -> list[float]:
        if not texts:
            return []
        return [float(x) for x in self._model.rerank(query, list(texts), batch_size=self.batch_size)]


def create_reranker(settings, threads: int | None = None) -> FastEmbedReranker:
    return FastEmbedReranker(settings.search_rerank_model, settings.model_cache_dir,
                             local_files_only=settings.local_only, threads=threads)


class LazyReranker:
    """Loads the reranker on first use (thread-safe); remembers a failure so requests fail fast."""

    def __init__(self, settings, reranker=None, threads: int | None = None) -> None:
        self._settings, self._reranker, self._threads, self._error = settings, reranker, threads, None
        self._lock = threading.Lock()

    def __call__(self) -> Reranker:
        if self._reranker is not None:
            return self._reranker
        with self._lock:
            if self._reranker is None and self._error is None:
                try:
                    self._reranker = create_reranker(self._settings, self._threads)
                except Exception as e:  # noqa: BLE001 - model missing / corrupt
                    self._error = f"{type(e).__name__}: {e}"
                    log.error("reranker unavailable", extra={"error": self._error})
            if self._reranker is None:
                raise RerankerUnavailable(self._error or "reranker not loaded")
            return self._reranker

    def status(self) -> dict:
        return {"model": self._settings.search_rerank_model, "enabled_by_default": self._settings.search_rerank,
                "loaded": self._reranker is not None, "error": self._error}


def rerank_order(chunk_ids: Sequence[int], scores: Sequence[float]) -> list[tuple[int, float]]:
    """(chunk_id, score) best first; equal scores keep the incoming (RRF) order. Pure, unit-tested."""
    if len(chunk_ids) != len(scores):
        raise ValueError("one score per candidate is required")
    order = sorted(range(len(chunk_ids)), key=lambda i: (-scores[i], i))
    return [(chunk_ids[i], float(scores[i])) for i in order]
