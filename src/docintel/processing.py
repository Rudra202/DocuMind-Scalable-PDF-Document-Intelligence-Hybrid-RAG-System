"""Process one claimed ingestion job: extract -> pages -> chunks -> embeddings -> completed.

Two stages, each committed separately so partial work survives a failure:

1. Extraction (skipped if already completed): pypdfium2 per-page text, B1 chunker.
   One transaction replaces the document's pages and chunks (idempotent re-run).
2. Embedding: chunks that still have no vector for this model are embedded
   `embed_store_batch` at a time; each batch is its own transaction. A retry
   continues where the previous attempt stopped - finished vectors are never recomputed.

A final transaction marks the document completed and the job succeeded together.
Memory per document: its pages and chunk texts only (never the whole corpus).
"""

import hashlib
import logging
import time
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from docintel import jobs
from docintel.chunking import Chunk, chunk_pages
from docintel.config import Settings
from docintel.db import vector_literal
from docintel.extraction import PDFValidationError, extract_pdf
from docintel.hashing import sha256_file
from docintel.storage import LocalFileStore

log = logging.getLogger(__name__)

CHUNKER_VERSION = "page-v1"  # bump if chunking logic changes (part of chunk_key)


class SourceMissing(RuntimeError):
    """No readable copy of the PDF was found (retryable: a drive may be reconnected)."""


class ExtractionReset(RuntimeError):
    """The document was reset for reprocessing while this job ran (retryable)."""


@dataclass
class ProcessResult:
    document_id: int
    pages: int = 0
    chunks: int = 0
    embedded: int = 0
    extract_s: float = 0.0
    embed_s: float = 0.0
    extraction_skipped: bool = False


def chunk_key(doc_sha256: str, c: Chunk, settings: Settings) -> str:
    """Stable identifier: same document bytes + same chunking parameters -> same key."""
    raw = (
        f"{doc_sha256}:{CHUNKER_VERSION}:{settings.chunk_size}:{settings.chunk_overlap}:"
        f"{c.page_number}:{c.char_start}:{c.char_end}"
    )
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def _source_file(conn: psycopg.Connection, doc: dict, settings: Settings) -> Path:
    """First readable file whose bytes really are this document (SHA-256 verified).

    Order: recorded store path, the store location under the current settings (in case the
    data folder moved), then every source path ever seen. A file that changed since it was
    registered is skipped, never ingested under the wrong identity.
    """
    candidates: list[Path] = []
    if doc["storage_path"]:
        candidates.append(Path(doc["storage_path"]))
    candidates.append(LocalFileStore(settings.originals_dir).path_for(doc["sha256"]))
    candidates += [
        Path(r["source_path"])
        for r in conn.execute(
            "SELECT source_path FROM document_sources WHERE document_id = %s ORDER BY last_seen_at DESC",
            (doc["id"],),
        ).fetchall()
    ]
    for p in dict.fromkeys(candidates):  # de-duplicated, order kept
        try:
            if p.is_file() and p.stat().st_size == doc["file_size_bytes"] and sha256_file(p) == doc["sha256"]:
                return p
        except OSError:
            continue
    raise SourceMissing(f"no readable copy of document {doc['id']} ({len(candidates)} paths checked)")


def process_job(conn: psycopg.Connection, job: jobs.Job, settings: Settings, embedder) -> ProcessResult:
    """Run the job. Raises PDFValidationError (permanent), LeaseLost, or other errors (retryable)."""
    with conn.transaction():
        jobs.fence(conn, job, settings.job_lease_s)
        # Row lock: the state read here (extraction_status) cannot change under us between
        # this read and the 'processing' mark; `reprocess` skips documents with a running job.
        doc = conn.execute(
            """
            SELECT id, sha256, original_filename, storage_path, file_size_bytes, extraction_status
            FROM documents WHERE id = %s FOR UPDATE
            """,
            (job.document_id,),
        ).fetchone()
        if doc is None:
            raise RuntimeError(f"document {job.document_id} not found")
        conn.execute(
            "UPDATE documents SET status = 'processing', error_code = NULL, error_message = NULL "
            "WHERE id = %s",
            (doc["id"],),
        )
    result = ProcessResult(document_id=doc["id"])

    if doc["extraction_status"] == "completed":
        result.extraction_skipped = True
    else:
        _extract_stage(conn, job, doc, settings, result)

    _embed_stage(conn, job, doc["id"], settings, embedder, result)

    with conn.transaction():
        jobs.fence(conn, job, settings.job_lease_s)
        state = conn.execute(
            "SELECT extraction_status FROM documents WHERE id = %s FOR UPDATE", (doc["id"],)
        ).fetchone()
        if state is None or state["extraction_status"] != "completed":
            # Someone reset the document (reprocess) after we read it: never mark it completed
            # with stale content. Retrying re-extracts it.
            raise ExtractionReset(f"document {doc['id']} extraction was reset during processing")
        counts = conn.execute(
            """
            SELECT
              (SELECT count(*) FROM chunks WHERE document_id = %(d)s) AS chunks,
              (SELECT count(*) FROM chunks c WHERE c.document_id = %(d)s AND NOT EXISTS (
                  SELECT 1 FROM embeddings e WHERE e.chunk_id = c.id AND e.model_name = %(m)s))
                AS missing
            """,
            {"d": doc["id"], "m": embedder.model_name},
        ).fetchone()
        if counts["missing"]:
            raise RuntimeError(f"{counts['missing']} chunks still have no embedding")
        conn.execute(
            """
            UPDATE documents SET status = 'completed', processed_at = now(), chunk_count = %s,
                   error_code = NULL, error_message = NULL
            WHERE id = %s
            """,
            (counts["chunks"], doc["id"]),
        )
        jobs.mark_succeeded(conn, job)
    return result


def _extract_stage(conn, job, doc, settings: Settings, result: ProcessResult) -> None:
    path = _source_file(conn, doc, settings)
    t0 = time.perf_counter()
    extracted = extract_pdf(path, settings.ocr_min_chars, settings.max_file_size_bytes,
                            settings.max_pages)
    chunks = chunk_pages(extracted.pages, settings.chunk_size, settings.chunk_overlap)
    result.extract_s = time.perf_counter() - t0
    result.pages, result.chunks = extracted.page_count, len(chunks)
    ocr_pages = extracted.ocr_page_numbers

    with conn.transaction():
        jobs.fence(conn, job, settings.job_lease_s)
        # Idempotent: replace whatever a previous attempt stored (cascades to chunks/embeddings).
        conn.execute("DELETE FROM pages WHERE document_id = %s", (doc["id"],))
        page_rows = conn.execute(
            """
            INSERT INTO pages (document_id, page_number, text, char_count, needs_ocr, status)
            SELECT %s, n, t, c, o, CASE WHEN o THEN 'ocr_required' ELSE 'extracted' END
            FROM unnest(%s::int[], %s::text[], %s::int[], %s::bool[]) AS u(n, t, c, o)
            RETURNING id, page_number
            """,
            (
                doc["id"],
                [p.page_number for p in extracted.pages],
                [p.text for p in extracted.pages],
                [p.char_count for p in extracted.pages],
                [p.needs_ocr for p in extracted.pages],
            ),
        ).fetchall()
        page_ids = {r["page_number"]: r["id"] for r in page_rows}
        if chunks:
            with conn.cursor() as cur, cur.copy(
                """
                COPY chunks (chunk_key, document_id, page_id, page_number, chunk_index, text,
                             char_start, char_end, char_count)
                FROM STDIN
                """
            ) as copy:
                for c in chunks:
                    copy.write_row(
                        (
                            chunk_key(doc["sha256"], c, settings),
                            doc["id"],
                            page_ids[c.page_number],
                            c.page_number,
                            c.chunk_index,
                            c.text,
                            c.char_start,
                            c.char_end,
                            len(c.text),
                        )
                    )
        conn.execute(
            """
            UPDATE documents
            SET page_count = %s, extraction_status = 'completed', chunk_count = %s,
                ocr_status = %s, ocr_page_count = %s,
                metadata = metadata || %s
            WHERE id = %s
            """,
            (
                extracted.page_count,
                len(chunks),
                "required" if ocr_pages else "not_needed",
                len(ocr_pages),
                Jsonb({"pdf": extracted.metadata, "chunker": CHUNKER_VERSION,
                       "chunk_size": settings.chunk_size, "chunk_overlap": settings.chunk_overlap}),
                doc["id"],
            ),
        )
    log.info(
        "extracted",
        extra={"job_id": job.id, "document_id": doc["id"], "pages": extracted.page_count,
               "chunks": len(chunks), "ocr_pages": len(ocr_pages),
               "seconds": round(result.extract_s, 3)},
    )


def _embed_stage(conn, job, document_id: int, settings: Settings, embedder, result: ProcessResult) -> None:
    while True:
        rows = conn.execute(
            """
            SELECT c.id, c.text FROM chunks c
            WHERE c.document_id = %s AND NOT EXISTS (
                SELECT 1 FROM embeddings e WHERE e.chunk_id = c.id AND e.model_name = %s)
            ORDER BY c.chunk_index
            LIMIT %s
            """,
            (document_id, embedder.model_name, settings.embed_store_batch),
        ).fetchall()
        if not rows:
            return
        t0 = time.perf_counter()
        vectors = embedder.embed_documents([r["text"] for r in rows])
        result.embed_s += time.perf_counter() - t0
        if vectors.shape != (len(rows), settings.embedding_dimensions):
            raise RuntimeError(f"embedder returned shape {vectors.shape}")
        with conn.transaction():
            jobs.fence(conn, job, settings.job_lease_s)
            conn.execute(
                """
                INSERT INTO embeddings (chunk_id, model_name, embedding, is_real)
                SELECT c, %s, v::vector, %s FROM unnest(%s::bigint[], %s::text[]) AS u(c, v)
                ON CONFLICT (chunk_id, model_name) DO NOTHING
                """,
                (
                    embedder.model_name,
                    bool(embedder.is_real),
                    [r["id"] for r in rows],
                    [vector_literal(v) for v in vectors],
                ),
            )
        result.embedded += len(rows)


def fail_permanently(conn: psycopg.Connection, job: jobs.Job, err: PDFValidationError) -> None:
    """Bad PDF: no retry. Document and job both record why."""
    with conn.transaction():
        jobs.record_failure(conn, job, err.code, str(err), permanent=True,
                            retry_base_s=0, retry_max_s=0)
        conn.execute(
            "UPDATE documents SET extraction_status = 'failed' WHERE id = %s", (job.document_id,)
        )
