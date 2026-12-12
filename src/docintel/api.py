"""Local HTTP API (B3): health + hybrid search. Run: python -m docintel serve

* Binds to 127.0.0.1 by default (local_only refuses other hosts).
* DB access through a small psycopg_pool pool (api_pool_min..api_pool_max connections).
* The query embedder (same local model as ingestion) is loaded once, lazily, and shared.
* Errors never echo connection strings, SQL or stack traces to clients.
"""

import logging
import threading
import uuid
from contextlib import asynccontextmanager, contextmanager
from typing import Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from docintel import __version__
from docintel.config import Settings, get_settings
from docintel.embeddings import create_embedder
from docintel.rerank import LazyReranker, RerankerUnavailable
from docintel.search import (
    EmbedderUnavailable,
    SearchResponse,
    SearchService,
    SearchValidationError,
    normalize_query,
)

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- request / response models

class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, max_length=1000, description="Natural-language or keyword query")
    top_k: int = Field(10, ge=1, le=50, description="Number of results to return")
    mode: Literal["hybrid", "fts", "vector"] = Field("hybrid", description="Retrieval mode")
    candidates: int | None = Field(None, ge=1, le=200, description="Per-retriever candidates before fusion")
    rrf_k: int = Field(60, ge=1, le=1000, description="RRF constant k")
    rerank: bool | None = Field(None, description="Rerank the top candidates with the local cross-encoder "
                                                  "(default: DOCINTEL_SEARCH_RERANK)")

    @field_validator("query")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        return normalize_query(v, 1000)  # SearchValidationError is a ValueError -> 422


class SearchHitOut(BaseModel):
    rank: int
    chunk_id: int
    document_id: int
    document_uid: str
    filename: str
    source_path: str | None
    sha256: str
    page_number: int
    chunk_index: int
    char_start: int
    char_end: int
    text: str
    rrf_score: float
    fts_rank: int | None
    fts_score: float | None
    vector_rank: int | None
    vector_distance: float | None
    vector_similarity: float | None
    rerank_score: float | None = None
    rank_before_rerank: int | None = None


class SearchResponseOut(BaseModel):
    query: str
    mode: str
    top_k: int
    candidates: int
    rrf_k: int
    model: str | None
    fts_match: str
    result_count: int
    results: list[SearchHitOut]
    warnings: list[str]
    timings_ms: dict[str, float]
    reranked: bool = False
    rerank_model: str | None = None


def to_out(resp: SearchResponse) -> SearchResponseOut:
    return SearchResponseOut(
        query=resp.query, mode=resp.mode, top_k=resp.top_k, candidates=resp.candidates,
        rrf_k=resp.rrf_k, model=resp.model, fts_match=resp.fts_match,
        result_count=len(resp.results),
        results=[SearchHitOut(**{**r.__dict__, "vector_similarity": r.vector_similarity}) for r in resp.results],
        warnings=resp.warnings, timings_ms=resp.timings_ms,
        reranked=resp.reranked, rerank_model=resp.rerank_model,
    )


# ---------------------------------------------------------------- runtime state

class _LazyEmbedder:
    """Loads the query embedder once; remembers a load failure so requests fail fast."""

    def __init__(self, settings: Settings, embedder=None) -> None:
        self._settings, self._embedder, self._error = settings, embedder, None
        self._lock = threading.Lock()

    def __call__(self):
        if self._embedder is not None:
            return self._embedder
        with self._lock:
            if self._embedder is None and self._error is None:
                try:
                    self._embedder = create_embedder(self._settings, threads=self._settings.api_embedding_threads)
                except Exception as e:  # noqa: BLE001 - model missing / corrupt / wrong dims
                    self._error = f"{type(e).__name__}: {e}"
                    log.error("query embedder unavailable", extra={"error": self._error})
            if self._embedder is None:
                raise EmbedderUnavailable(self._error or "embedder not loaded")
            return self._embedder

    def status(self) -> dict:
        return {"model": self._settings.embedding_model if self._settings.embedder == "fastembed"
                else "fake", "loaded": self._embedder is not None, "error": self._error}


def _make_pool(settings: Settings):
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    return ConnectionPool(
        settings.dsn(), min_size=settings.api_pool_min, max_size=settings.api_pool_max,
        kwargs={"autocommit": True, "row_factory": dict_row,
                "connect_timeout": settings.db_connect_timeout_s,
                "application_name": "docintel-api"},
        timeout=settings.db_connect_timeout_s, open=False, name="docintel-api",
    )


def create_app(settings: Settings | None = None, embedder=None, service: SearchService | None = None,
               reranker=None) -> FastAPI:
    """App factory. Tests pass `settings` (test DB), a fake `embedder`, or a stub `service`."""
    settings = settings or get_settings()
    state: dict = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if service is not None:
            state["service"], state["pool"], state["embedder"] = service, None, None
            yield
            return
        pool = _make_pool(settings)
        pool.open(wait=False)  # start even if the DB is down; /health reports it
        lazy = _LazyEmbedder(settings, embedder)
        lazy_rr = LazyReranker(settings, reranker, threads=settings.api_embedding_threads)

        @contextmanager
        def conn_factory():
            with pool.connection() as c:
                yield c

        state.update(pool=pool, embedder=lazy, reranker=lazy_rr,
                     service=SearchService(settings, conn_factory, lazy, lazy_rr))
        try:
            lazy()  # load the model at startup (~1 s) so the first request is not slow
        except EmbedderUnavailable:
            pass  # recorded; /health shows "degraded" and hybrid search falls back to full-text
        if settings.search_rerank:
            try:
                lazy_rr()  # only preloaded when reranking is on by default
            except RerankerUnavailable:
                pass  # recorded; searches keep the RRF order with a warning
        try:
            yield
        finally:
            pool.close()

    app = FastAPI(
        title="docintel search API",
        version=__version__,
        description="Local hybrid search (PostgreSQL full-text + pgvector, fused with RRF) over ingested PDFs.",
        lifespan=lifespan,
    )

    def get_service() -> SearchService:
        return state["service"]

    @app.exception_handler(psycopg.OperationalError)
    async def _db_down(request: Request, exc: psycopg.OperationalError):
        log.error("database unavailable", extra={"path": request.url.path, "error_type": type(exc).__name__})
        return JSONResponse(status_code=503, content={"detail": "database unavailable"})

    @app.exception_handler(psycopg.Error)
    async def _db_error(request: Request, exc: psycopg.Error):
        ref = uuid.uuid4().hex[:12]
        log.error("database error", extra={"path": request.url.path, "ref": ref,
                                           "error_type": type(exc).__name__, "error": str(exc)})
        return JSONResponse(status_code=500, content={"detail": "search failed", "ref": ref})

    @app.exception_handler(TimeoutError)
    async def _pool_timeout(request: Request, exc: TimeoutError):
        # psycopg_pool.PoolTimeout subclasses OperationalError in recent versions; keep a guard.
        return JSONResponse(status_code=503, content={"detail": "database unavailable"})

    @app.get("/health", summary="Service health")
    def health():
        out = {"status": "ok", "version": __version__,
               "database": {"ok": False}, "embedder": None}
        lazy = state.get("embedder")
        out["embedder"] = lazy.status() if lazy is not None else {"model": None, "loaded": None, "error": None}
        rr = state.get("reranker")
        out["reranker"] = rr.status() if rr is not None else None
        pool = state.get("pool")
        if pool is None:  # stub service (tests)
            out["database"] = {"ok": True, "note": "stub service"}
            return out
        try:
            with pool.connection(timeout=min(5, settings.db_connect_timeout_s)) as c:
                row = c.execute(
                    """
                    SELECT (SELECT extversion FROM pg_extension WHERE extname = 'vector') AS pgvector,
                           (SELECT count(*) FROM schema_migrations) AS migrations,
                           (SELECT count(*) FROM documents WHERE status = 'completed') AS documents,
                           (SELECT count(*) FROM chunks) AS chunks,
                           (SELECT count(*) FROM embeddings) AS embeddings
                    """
                ).fetchone()
            out["database"] = {"ok": True, **row}
        except Exception as e:  # noqa: BLE001 - report, never raise
            out["status"] = "unavailable"
            out["database"] = {"ok": False, "error": type(e).__name__}
            return JSONResponse(status_code=503, content=out)
        if out["embedder"].get("error"):
            out["status"] = "degraded"  # full-text search still works
        return out

    def _run(svc: SearchService, req: SearchRequest) -> SearchResponseOut:
        try:
            resp = svc.search(req.query, top_k=req.top_k, mode=req.mode,
                              candidates=req.candidates, rrf_k=req.rrf_k, rerank=req.rerank)
        except SearchValidationError as e:
            raise HTTPException(status_code=422, detail=str(e)) from None
        except EmbedderUnavailable as e:
            raise HTTPException(status_code=503, detail=f"vector retrieval unavailable: {e}") from None
        return to_out(resp)

    @app.post("/search", response_model=SearchResponseOut, summary="Hybrid search (JSON body)")
    def search_post(req: SearchRequest, svc: SearchService = Depends(get_service)):
        return _run(svc, req)

    @app.get("/search", response_model=SearchResponseOut, summary="Hybrid search (query string)")
    def search_get(
        q: str = Query(..., min_length=1, max_length=1000, description="Query text"),
        top_k: int = Query(10, ge=1, le=50),
        mode: Literal["hybrid", "fts", "vector"] = Query("hybrid"),
        candidates: int | None = Query(None, ge=1, le=200),
        rrf_k: int = Query(60, ge=1, le=1000),
        rerank: bool | None = Query(None),
        svc: SearchService = Depends(get_service),
    ):
        try:
            req = SearchRequest(query=q, top_k=top_k, mode=mode, candidates=candidates, rrf_k=rrf_k,
                                rerank=rerank)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=_first_error(e)) from None
        return _run(svc, req)

    return app


def _first_error(e: ValueError) -> str:
    errors = getattr(e, "errors", None)
    if callable(errors):
        try:
            return errors()[0]["msg"]
        except Exception:  # noqa: BLE001
            pass
    return str(e)
