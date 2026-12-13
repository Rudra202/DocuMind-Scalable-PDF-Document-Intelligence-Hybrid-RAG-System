"""Local HTTP API (B3): health + hybrid search; B11 adds the document library for the web app
(upload, list, status, stats, original PDFs). Run: python -m docintel serve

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
from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from docintel import __version__
from docintel.config import Settings, get_settings
from docintel import library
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
               "database": {"ok": False}, "embedder": None,
               "upload": {"max_size_mb": settings.upload_max_size_mb}}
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

    # ------------------------------------------------------------ B11: document library

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "HEAD", "OPTIONS"],
        allow_headers=["Content-Type", "Range"],
        expose_headers=["Content-Disposition", "Content-Range", "Accept-Ranges", "Content-Length"],
        allow_credentials=False,
        max_age=600,
    )

    @contextmanager
    def db():
        pool = state.get("pool")
        if pool is None:
            raise HTTPException(status_code=503, detail="database unavailable")
        with pool.connection() as c:
            yield c

    def _in_db(fn, *args, **kwargs):
        with db() as c:
            return fn(c, *args, **kwargs)

    @app.get("/stats", summary="Library statistics (documents, pages, chunks, queue)")
    def stats():
        return _in_db(library.library_stats)

    @app.get("/documents", summary="List documents (filter by filename / status, paginated)")
    def documents_list(
        q: str | None = Query(None, max_length=200, description="Case-insensitive filename filter"),
        status: Literal["pending", "processing", "completed", "failed"] | None = Query(None),
        sort: Literal["newest", "oldest", "name", "largest"] = Query("newest"),
        limit: int = Query(25, ge=1, le=100),
        offset: int = Query(0, ge=0, le=1_000_000),
    ):
        return _in_db(library.list_documents, q=(q or "").strip() or None, status=status, sort=sort,
                      limit=limit, offset=offset)

    @app.get("/documents/batch", summary="Status of several documents (upload polling)")
    def documents_batch(ids: str = Query(..., max_length=2000, description="Comma-separated document ids")):
        try:
            id_list = sorted({int(x) for x in ids.split(",") if x.strip()})
        except ValueError:
            raise HTTPException(status_code=422, detail="ids must be comma-separated integers") from None
        if not id_list or len(id_list) > 100 or any(i < 1 for i in id_list):
            raise HTTPException(status_code=422, detail="give 1-100 positive document ids")
        return {"items": _in_db(library.get_documents, id_list)}

    @app.get("/documents/{document_id}", summary="Document details and processing status")
    def document_detail(document_id: int = Path(..., ge=1, le=2**62)):
        doc = _in_db(library.get_document, document_id)
        if doc is None:
            raise HTTPException(status_code=404, detail="document not found")
        return doc

    @app.get("/documents/{document_id}/file", summary="Original PDF (inline, or download=true)",
             response_class=FileResponse)
    def document_file(document_id: int = Path(..., ge=1, le=2**62),
                      download: bool = Query(False, description="Send as an attachment")):
        try:
            original = _in_db(library.resolve_original, settings, document_id)
        except FileNotFoundError:
            log.warning("original file missing", extra={"document_id": document_id})
            raise HTTPException(status_code=404, detail="original PDF is not available on this machine") from None
        if original is None:
            raise HTTPException(status_code=404, detail="document not found")
        # FileResponse answers Range requests (206) itself; browsers' PDF viewers use them.
        return FileResponse(
            original.path, media_type="application/pdf", filename=original.filename,
            content_disposition_type="attachment" if download else "inline",
            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=0, must-revalidate"},
        )

    @app.post("/documents/upload", summary="Upload one PDF (raw application/pdf body)",
              status_code=201, responses={200: {"description": "Duplicate of an existing document"}})
    async def document_upload(request: Request,
                              filename: str = Query(..., min_length=1, max_length=255,
                                                    description="Original file name (must end in .pdf)")):
        spooled = None
        try:
            name = library.safe_filename(filename)
            if not library.content_type_ok(request.headers.get("content-type")):
                raise library.UploadRejected("Content-Type must be application/pdf", "unsupported_media_type", 415)
            declared = request.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > settings.upload_max_size_bytes:
                raise library.UploadRejected(
                    f"file is larger than the {settings.upload_max_size_mb} MB upload limit", "too_large", 413)
            spool = await run_in_threadpool(library.UploadSpool, settings)
            try:
                async for chunk in request.stream():
                    if chunk:
                        spool.write(chunk)
                spooled = spool.finish()
            except BaseException:
                spool.discard()
                raise
            library.check_spooled(spooled, settings)
            if state.get("pool") is None:
                raise HTTPException(status_code=503, detail="database unavailable")
            result = await run_in_threadpool(_in_db, library.register_upload, settings, spooled, name)
        except library.UploadRejected as e:
            if spooled is not None:
                spooled.path.unlink(missing_ok=True)
            return JSONResponse(status_code=e.status, content={"detail": str(e), "code": e.code})
        except BaseException:
            if spooled is not None:
                spooled.path.unlink(missing_ok=True)
            raise
        doc = result["document"]
        body = {
            "filename": name,
            "duplicate": result["duplicate"],
            "status": "duplicate" if result["duplicate"] else "queued",
            "message": ("Identical content is already in the library (SHA-256 match); nothing new was queued."
                        if result["duplicate"] else "Uploaded and queued for processing."),
            "document_id": doc["id"],
            "job_id": doc["job"]["id"] if doc["job"] else None,
            "document": doc,
        }
        return JSONResponse(status_code=200 if result["duplicate"] else 201, content=body)

    return app


def _first_error(e: ValueError) -> str:
    errors = getattr(e, "errors", None)
    if callable(errors):
        try:
            return errors()[0]["msg"]
        except Exception:  # noqa: BLE001
            pass
    return str(e)
