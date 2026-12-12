"""Turn text into vectors.

FastEmbedEmbedder: real local model (default bge-small-en-v1.5, 384 dimensions, MIT).
FakeEmbedder: deterministic random vectors for large performance simulations ONLY (AD-10).
It carries no meaning; never use it for retrieval-quality results.
"""

import hashlib
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

import numpy as np


class Embedder(Protocol):
    model_name: str
    dimensions: int
    is_real: bool

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray: ...

    def embed_query(self, text: str) -> np.ndarray: ...


class FastEmbedEmbedder:
    is_real = True

    def __init__(
        self,
        model_name: str = "BAAI/bge-small-en-v1.5",
        cache_dir: str | Path = "models",
        batch_size: int = 16,
        query_prefix: str = "",
        threads: int | None = None,
        local_files_only: bool = False,
    ) -> None:
        from fastembed import TextEmbedding  # imported here: loading onnxruntime is slow

        supported = {m["model"]: m for m in TextEmbedding.list_supported_models()}
        if model_name not in supported:
            raise ValueError(f"unsupported embedding model: {model_name}")
        self.model_name = model_name
        self.dimensions = int(supported[model_name]["dim"])
        self.batch_size = batch_size
        self.query_prefix = query_prefix
        Path(cache_dir).mkdir(parents=True, exist_ok=True)
        kwargs = {"local_files_only": True} if local_files_only else {}
        self._model = TextEmbedding(
            model_name=model_name, cache_dir=str(cache_dir), threads=threads, **kwargs
        )

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, self.dimensions), dtype=np.float32)
        vectors = self._model.embed(list(texts), batch_size=self.batch_size)
        return np.asarray(list(vectors), dtype=np.float32)

    def embed_query(self, text: str) -> np.ndarray:
        return self.embed_documents([self.query_prefix + text])[0]


class FakeEmbedder:
    """Same text -> same unit vector. Fast and meaningless: performance tests only."""

    is_real = False

    def __init__(self, dimensions: int = 384) -> None:
        self.dimensions = dimensions
        self.model_name = f"fake-hash-{dimensions}"

    def _vector(self, text: str) -> np.ndarray:
        seed = int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "little")
        v = np.random.default_rng(seed).standard_normal(self.dimensions).astype(np.float32)
        return v / np.linalg.norm(v)

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, self.dimensions), dtype=np.float32)
        return np.stack([self._vector(t) for t in texts])

    def embed_query(self, text: str) -> np.ndarray:
        return self._vector(text)


def create_embedder(settings, threads: int | None = None) -> "FastEmbedEmbedder | FakeEmbedder":
    """Build the configured embedder.

    `embedder = "fake"` is for pipeline/performance simulation only (AD-10); every
    vector it produces is stored with is_real = false so results are never mixed up.
    With local_only (default) the model must already be in model_cache_dir: no download.
    """
    if settings.embedder == "fake":
        return FakeEmbedder(settings.embedding_dimensions)
    embedder = FastEmbedEmbedder(
        model_name=settings.embedding_model,
        cache_dir=settings.model_cache_dir,
        batch_size=settings.embedding_batch_size,
        query_prefix=settings.query_prefix,
        threads=threads,
        local_files_only=settings.local_only,
    )
    if embedder.dimensions != settings.embedding_dimensions:
        raise ValueError(
            f"model {embedder.model_name} has {embedder.dimensions} dimensions, "
            f"but the database column is vector({settings.embedding_dimensions})"
        )
    return embedder
