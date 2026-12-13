"""Document library for the web app (B11): listing, details, processing stage, stats, original
files and browser uploads.

Nothing here re-implements ingestion. An upload is streamed to a temporary file, checked, and
then handed to the SAME `registration.register_paths` the CLI uses (validation -> SHA-256 ->
dedupe -> originals store -> document row -> queued job). The existing worker processes it.

Safety rules:
* Clients only ever send document ids; file locations come from the database and the store.
* No server filesystem path is ever returned; error messages are scrubbed of paths.
* All SQL uses server-side parameters.
"""

import hashlib
import logging
import os
import re
import shutil
import tempfile
import threading
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path

import psycopg

from docintel.config import Settings
from docintel.extraction import PDFValidationError, validate_pdf
from docintel.hashing import sha256_file
from docintel.registration import RegistrationStats, register_paths
from docintel.storage import LocalFileStore

log = logging.getLogger(__name__)

DOCUMENT_STATUSES = ("pending", "processing", "completed", "failed")
SORTS = {
    "newest": "d.created_at DESC, d.id DESC",
    "oldest": "d.created_at ASC, d.id ASC",
    "name": "lower(d.original_filename) ASC, d.id ASC",
    "largest": "d.file_size_bytes DESC, d.id DESC",
}
ALLOWED_UPLOAD_TYPES = frozenset({"application/pdf", "application/x-pdf"})
_MAX_FILENAME_CHARS = 150


class UploadRejected(Exception):
    """The upload is refused before anything reaches the database. `status` is the HTTP code."""

    def __init__(self, message: str, code: str, status: int = 400) -> None:
        super().__init__(message)
        self.code, self.status = code, status


# ---------------------------------------------------------------- filenames and messages

_UNSAFE_CHARS = re.compile(r"[^\w\-. ()\[\]+,&@']", re.UNICODE)
_RUNS = re.compile(r"[ _]{2,}")


def safe_filename(raw: str | None) -> str:
    """A display/storage name that cannot escape a directory or carry control characters.

    Keeps only the last path component (both / and \\ separators), removes control and unsafe
    characters, strips leading dots, caps the length and requires a .pdf extension.
    Raises UploadRejected when no usable .pdf name remains.
    """
    if not raw or not raw.strip():
        raise UploadRejected("a filename is required", "missing_filename", 400)
    name = unicodedata.normalize("NFC", raw).replace("\\", "/").split("/")[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C")  # control/format chars
    name = _RUNS.sub(" ", _UNSAFE_CHARS.sub("_", name)).strip(" .")
    stem, ext = os.path.splitext(name)
    if ext.lower() != ".pdf":
        raise UploadRejected("only .pdf files are accepted", "not_pdf_extension", 415)
    stem = stem.strip(" ._") or "document"
    if len(stem) > _MAX_FILENAME_CHARS:
        stem = stem[:_MAX_FILENAME_CHARS].rstrip(" ._") or "document"
    return f"{stem}.pdf"


_WIN_PATH = re.compile(r"(?:[A-Za-z]:|\\\\)[\\/][^\s'\"<>|]*")
_POSIX_PATH = re.compile(r"(?<![\w.:/])/(?:[^\s/'\"<>|]+/)+[^\s/'\"<>|]*")


def scrub_message(message: str | None) -> str | None:
    """Remove filesystem paths from an error message before it is shown in the browser."""
    if message is None:
        return None
    return _POSIX_PATH.sub("<path>", _WIN_PATH.sub("<path>", message))


def content_type_ok(header: str | None) -> bool:
    if not header:
        return False
    return header.split(";", 1)[0].strip().lower() in ALLOWED_UPLOAD_TYPES


# ---------------------------------------------------------------- read models

_DOC_COLUMNS = """
    d.id, d.document_uid::text AS document_uid, d.original_filename, d.sha256, d.file_size_bytes,
    d.page_count, d.chunk_count, d.status, d.extraction_status, d.ocr_status, d.ocr_page_count,
    d.error_code, d.error_message, d.created_at, d.updated_at, d.processed_at,
    j.id AS job_id, j.status AS job_status, j.attempts AS job_attempts,
    j.max_attempts AS job_max_attempts, j.available_at AS job_available_at,
    j.started_at AS job_started_at, j.completed_at AS job_completed_at,
    j.error_code AS job_error_code, j.last_error AS job_last_error,
    EXISTS (SELECT 1 FROM document_sources s
            WHERE s.document_id = d.id AND s.superseded_at IS NULL) AS has_current_source
"""
_LATEST_JOB = """
    LEFT JOIN LATERAL (
        SELECT * FROM ingestion_jobs ij WHERE ij.document_id = d.id ORDER BY ij.id DESC LIMIT 1
    ) j ON true
"""


def processing_stage(row: dict) -> str:
    """Honest lifecycle stage from stored state only (no invented percentages).

    queued | retry_scheduled | extracting | embedding | completed | failed
    """
    status = row["status"]
    if status in ("completed", "failed"):
        return status
    if status == "processing" or row.get("job_status") == "running":
        return "embedding" if row.get("extraction_status") == "completed" else "extracting"
    if row.get("job_status") == "queued" and (row.get("job_attempts") or 0) > 0:
        return "retry_scheduled"  # an earlier attempt failed transiently; waits for backoff
    return "queued"


def _iso(v):
    return v.isoformat() if v is not None else None


def document_out(row: dict, embedded_chunks: int | None = None) -> dict:
    job = None
    if row.get("job_id") is not None:
        job = {
            "id": row["job_id"], "status": row["job_status"], "attempts": row["job_attempts"],
            "max_attempts": row["job_max_attempts"], "available_at": _iso(row["job_available_at"]),
            "started_at": _iso(row["job_started_at"]), "completed_at": _iso(row["job_completed_at"]),
            "error_code": row["job_error_code"], "last_error": scrub_message(row["job_last_error"]),
        }
    out = {
        "id": row["id"], "document_uid": row["document_uid"], "filename": row["original_filename"],
        "sha256": row["sha256"].strip(), "file_size_bytes": row["file_size_bytes"],
        "page_count": row["page_count"], "chunk_count": row["chunk_count"],
        "status": row["status"], "stage": processing_stage(row),
        "extraction_status": row["extraction_status"], "ocr_status": row["ocr_status"],
        "ocr_page_count": row["ocr_page_count"],
        "error_code": row["error_code"], "error_message": scrub_message(row["error_message"]),
        "created_at": _iso(row["created_at"]), "updated_at": _iso(row["updated_at"]),
        "processed_at": _iso(row["processed_at"]),
        "searchable": row["status"] == "completed" and bool(row["has_current_source"]),
        "job": job,
    }
    if embedded_chunks is not None:
        out["embedded_chunks"] = embedded_chunks
    return out


def _like_pattern(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def list_documents(conn: psycopg.Connection, *, q: str | None = None, status: str | None = None,
                   sort: str = "newest", limit: int = 25, offset: int = 0) -> dict:
    if status is not None and status not in DOCUMENT_STATUSES:
        raise ValueError(f"status must be one of {', '.join(DOCUMENT_STATUSES)}")
    if sort not in SORTS:
        raise ValueError(f"sort must be one of {', '.join(SORTS)}")
    where, params = ["true"], {}
    if q:
        where.append("d.original_filename ILIKE %(q)s ESCAPE '\\'")
        params["q"] = _like_pattern(q)
    if status:
        where.append("d.status = %(status)s")
        params["status"] = status
    cond = " AND ".join(where)
    total = conn.execute(f"SELECT count(*) AS n FROM documents d WHERE {cond}", params).fetchone()["n"]
    rows = conn.execute(
        f"SELECT {_DOC_COLUMNS} FROM documents d {_LATEST_JOB} WHERE {cond} "
        f"ORDER BY {SORTS[sort]} LIMIT %(limit)s OFFSET %(offset)s",  # sort is whitelisted above
        {**params, "limit": limit, "offset": offset},
    ).fetchall()
    return {"total": total, "limit": limit, "offset": offset,
            "items": [document_out(r) for r in rows]}


def get_document(conn: psycopg.Connection, document_id: int, *, with_progress: bool = True) -> dict | None:
    row = conn.execute(
        f"SELECT {_DOC_COLUMNS} FROM documents d {_LATEST_JOB} WHERE d.id = %s", (document_id,)
    ).fetchone()
    if row is None:
        return None
    embedded = None
    if with_progress:
        # Real progress: chunks that already have a stored embedding (any model).
        embedded = conn.execute(
            """
            SELECT count(DISTINCT e.chunk_id) AS n FROM embeddings e JOIN chunks c ON c.id = e.chunk_id
            WHERE c.document_id = %s
            """,
            (document_id,),
        ).fetchone()["n"]
    return document_out(row, embedded)


def get_documents(conn: psycopg.Connection, ids: list[int]) -> list[dict]:
    """Several documents at once (status polling for an upload batch)."""
    if not ids:
        return []
    rows = conn.execute(
        f"SELECT {_DOC_COLUMNS} FROM documents d {_LATEST_JOB} WHERE d.id = ANY(%s::bigint[]) ORDER BY d.id",
        (ids,),
    ).fetchall()
    counts = {
        r["document_id"]: r["n"]
        for r in conn.execute(
            """
            SELECT c.document_id, count(DISTINCT e.chunk_id) AS n
            FROM chunks c JOIN embeddings e ON e.chunk_id = c.id
            WHERE c.document_id = ANY(%s::bigint[]) GROUP BY c.document_id
            """,
            (ids,),
        ).fetchall()
    }
    return [document_out(r, counts.get(r["id"], 0)) for r in rows]


def library_stats(conn: psycopg.Connection) -> dict:
    row = conn.execute(
        """
        SELECT (SELECT count(*) FROM documents) AS total_documents,
               (SELECT count(*) FROM documents WHERE status = 'completed') AS completed,
               (SELECT count(*) FROM documents WHERE status = 'processing') AS processing,
               (SELECT count(*) FROM documents WHERE status = 'pending') AS pending,
               (SELECT count(*) FROM documents WHERE status = 'failed') AS failed,
               (SELECT count(*) FROM pages) AS total_pages,
               (SELECT count(*) FROM chunks) AS total_chunks,
               (SELECT count(*) FROM embeddings) AS total_embeddings,
               (SELECT coalesce(sum(file_size_bytes), 0) FROM documents) AS total_bytes,
               (SELECT count(*) FROM ingestion_jobs WHERE status = 'queued') AS jobs_queued,
               (SELECT count(*) FROM ingestion_jobs WHERE status = 'running') AS jobs_running,
               (SELECT count(*) FROM ingestion_jobs WHERE status = 'failed') AS jobs_failed,
               (SELECT min(available_at) FROM ingestion_jobs
                 WHERE status = 'queued' AND available_at <= now()) AS oldest_due_job_at,
               (SELECT max(updated_at) FROM ingestion_jobs) AS last_job_activity_at
        """
    ).fetchone()
    return {k: (_iso(v) if k.endswith("_at") else v) for k, v in row.items()}


# ---------------------------------------------------------------- original files

class _VerifiedPaths:
    """Remembers (path, size, mtime) triples whose SHA-256 was verified, so a browser PDF viewer
    issuing many Range requests does not re-hash a large file every time."""

    def __init__(self, max_entries: int = 2048) -> None:
        self._ok: dict[tuple[str, int, int], str] = {}
        self._lock = threading.Lock()
        self._max = max_entries

    def verified(self, path: Path, sha256: str, size: int) -> bool:
        st = path.stat()
        if st.st_size != size:
            return False
        key = (str(path), st.st_size, st.st_mtime_ns)
        with self._lock:
            if self._ok.get(key) == sha256:
                return True
        if sha256_file(path) != sha256:
            return False
        with self._lock:
            if len(self._ok) >= self._max:
                self._ok.clear()
            self._ok[key] = sha256
        return True


_VERIFIED = _VerifiedPaths()


@dataclass(frozen=True)
class OriginalFile:
    path: Path  # internal only: never serialised to clients
    filename: str
    size: int


def resolve_original(conn: psycopg.Connection, settings: Settings, document_id: int) -> OriginalFile | None:
    """Locate the stored original of a document, the same way the worker does.

    Candidates come only from the database (recorded store path, store path for the SHA-256,
    recorded source paths), and a candidate is served only if its bytes hash to the document's
    SHA-256. Returns None if the document does not exist; raises FileNotFoundError if it exists
    but no verified copy is on disk.
    """
    doc = conn.execute(
        "SELECT id, sha256, original_filename, storage_path, file_size_bytes FROM documents WHERE id = %s",
        (document_id,),
    ).fetchone()
    if doc is None:
        return None
    sha = doc["sha256"].strip()
    candidates: list[Path] = []
    if doc["storage_path"]:
        candidates.append(Path(doc["storage_path"]))
    candidates.append(LocalFileStore(settings.originals_dir).path_for(sha))
    candidates += [
        Path(r["source_path"])
        for r in conn.execute(
            "SELECT source_path FROM document_sources WHERE document_id = %s "
            "ORDER BY (superseded_at IS NULL) DESC, last_seen_at DESC",
            (document_id,),
        ).fetchall()
    ]
    for p in dict.fromkeys(candidates):
        try:
            if p.is_file() and p.suffix.lower() == ".pdf" and _VERIFIED.verified(p, sha, doc["file_size_bytes"]):
                return OriginalFile(path=p, filename=doc["original_filename"], size=doc["file_size_bytes"])
        except OSError:
            continue
    raise FileNotFoundError(f"no verified copy of document {document_id} on disk")


# ---------------------------------------------------------------- uploads

@dataclass
class SpooledUpload:
    """An upload written to a private temp file, with its size and SHA-256 computed while streaming."""

    path: Path
    size: int
    sha256: str


class UploadSpool:
    """Incrementally writes one upload to data/uploads/.incoming, enforcing the size limit."""

    def __init__(self, settings: Settings) -> None:
        self.max_bytes = settings.upload_max_size_bytes
        incoming = settings.uploads_dir / ".incoming"
        incoming.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=incoming, prefix="upload-", suffix=".part")
        self.path = Path(tmp)
        self._f = os.fdopen(fd, "wb")
        self._h = hashlib.sha256()
        self.size = 0

    def write(self, chunk: bytes) -> None:
        self.size += len(chunk)
        if self.size > self.max_bytes:
            raise UploadRejected(
                f"file is larger than the {self.max_bytes // (1024 * 1024)} MB upload limit", "too_large", 413)
        self._h.update(chunk)
        self._f.write(chunk)

    def finish(self) -> SpooledUpload:
        self._f.close()
        return SpooledUpload(self.path, self.size, self._h.hexdigest())

    def discard(self) -> None:
        try:
            self._f.close()
        finally:
            self.path.unlink(missing_ok=True)


def check_spooled(spooled: SpooledUpload, settings: Settings) -> None:
    """Reject empty / oversized / non-PDF content (signature check) before registration."""
    try:
        validate_pdf(spooled.path, settings.upload_max_size_bytes)
    except PDFValidationError as e:
        status = {"empty": 400, "too_large": 413, "not_pdf": 415}.get(e.code, 400)
        message = {"empty": "file is empty",
                   "too_large": f"file is larger than the {settings.upload_max_size_mb} MB upload limit",
                   "not_pdf": "file content is not a PDF (missing %PDF- signature)"}.get(e.code, "invalid PDF")
        raise UploadRejected(message, e.code, status) from None


def _find_by_sha(conn: psycopg.Connection, sha256: str) -> int | None:
    row = conn.execute("SELECT id FROM documents WHERE sha256 = %s", (sha256,)).fetchone()
    return row["id"] if row else None


def register_upload(conn: psycopg.Connection, settings: Settings, spooled: SpooledUpload,
                    filename: str) -> dict:
    """Hand a checked upload to the existing registration pipeline.

    Duplicate content (same SHA-256 as an existing document) is reported without registering
    anything: no new document, no new source row, no new job. Otherwise the file is moved to
    data/uploads/<random>/<safe name> and registered with `register_paths`, which copies it into
    the originals store and queues exactly one job. The temporary upload copy is then removed
    when the store holds the original (DOCINTEL_STORE_ORIGINALS=true, the default).
    """
    existing = _find_by_sha(conn, spooled.sha256)
    if existing is not None:
        spooled.path.unlink(missing_ok=True)
        return {"duplicate": True, "document": get_document(conn, existing)}

    folder = settings.uploads_dir / uuid.uuid4().hex
    folder.mkdir(parents=True, exist_ok=False)
    target = folder / filename
    # Defence in depth: the sanitised name must stay inside the new folder.
    if target.resolve().parent != folder.resolve():
        spooled.path.unlink(missing_ok=True)
        shutil.rmtree(folder, ignore_errors=True)
        raise UploadRejected("unsafe filename", "unsafe_filename", 400)
    os.replace(spooled.path, target)

    store = LocalFileStore(settings.originals_dir) if settings.store_originals else None
    stats = RegistrationStats()
    try:
        register_paths(conn, [target], settings, store, stats)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    document_id = _find_by_sha(conn, spooled.sha256)
    if document_id is None:  # unreadable while registering: nothing was written
        shutil.rmtree(folder, ignore_errors=True)
        log.error("upload not registered", extra={"errors": stats.errors[:3]})
        raise RuntimeError("upload could not be registered")
    if store is not None:
        stored = conn.execute("SELECT storage_path FROM documents WHERE id = %s", (document_id,)).fetchone()
        if stored and stored["storage_path"] and Path(stored["storage_path"]).is_file():
            shutil.rmtree(folder, ignore_errors=True)  # the originals store is authoritative
    log.info("upload registered", extra={"document_id": document_id, "registered": stats.registered,
                                         "duplicates": stats.duplicates, "jobs_created": stats.jobs_created})
    # A concurrent upload of the same bytes may have won the insert race: then it is a duplicate.
    return {"duplicate": stats.registered == 0, "document": get_document(conn, document_id),
            "jobs_created": stats.jobs_created}
