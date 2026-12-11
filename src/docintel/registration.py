"""Discover PDFs and register them: validate -> SHA-256 -> dedupe -> document row -> job.

Memory stays bounded: files are discovered lazily and handled `register_batch_size` at a
time, one transaction per batch. Nothing here reads PDF text; extraction is the workers' job.

Resume after interruption: a file whose path, size and modification time are already
recorded in document_sources is skipped without being hashed again ("already_known").
Re-running a bulk ingest is therefore cheap and never creates duplicates.
"""

import logging
import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from itertools import islice
from pathlib import Path

import psycopg

from docintel import jobs
from docintel.config import Settings
from docintel.extraction import PDFValidationError, validate_pdf
from docintel.hashing import sha256_file
from docintel.storage import DocumentStore

log = logging.getLogger(__name__)

_MAX_ERRORS_KEPT = 200


@dataclass
class RegistrationStats:
    discovered: int = 0
    registered: int = 0  # new, valid documents queued for processing
    duplicates: int = 0  # same content as an existing document, new path
    already_known: int = 0  # same path/size/mtime as a previous run (resume)
    invalid: int = 0  # registered as failed (empty, too large, not a PDF)
    unreadable: int = 0  # vanished or unreadable before hashing: NOT in the database
    skipped_non_pdf: int = 0  # files without a .pdf extension (not counted as discovered)
    jobs_created: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)

    def add_error(self, path: str, message: str) -> None:
        if len(self.errors) < _MAX_ERRORS_KEPT:
            self.errors.append((path, message))

    def as_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k != "errors"}
        d["errors_shown"] = len(self.errors)
        return d


def discover_pdfs(root: str | Path, stats: RegistrationStats | None = None) -> Iterator[Path]:
    """Yield *.pdf files (any case) under root, recursively, in a stable order, lazily.

    A single file path is yielded as-is if it ends in .pdf. Symlinked directories are not
    followed (avoids cycles).
    """
    root = Path(root)
    if root.is_file():
        if root.suffix.lower() == ".pdf":
            yield root
        elif stats is not None:
            stats.skipped_non_pdf += 1
        return
    if not root.is_dir():
        raise FileNotFoundError(f"not a file or directory: {root}")
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for name in sorted(filenames):
            if name.lower().endswith(".pdf"):
                yield Path(dirpath) / name
            elif stats is not None:
                stats.skipped_non_pdf += 1


def _batched(items: Iterable[Path], size: int) -> Iterator[list[Path]]:
    it = iter(items)
    while batch := list(islice(it, size)):
        yield batch


@dataclass
class _FileInfo:
    path: Path
    key: str  # normalised absolute path used as document_sources.source_path
    size: int
    mtime: datetime
    sha256: str = ""
    error_code: str | None = None
    error_message: str | None = None
    storage_path: str | None = None


def _source_key(path: Path) -> str:
    return str(path.resolve())


def register_paths(
    conn: psycopg.Connection,
    paths: Iterable[Path],
    settings: Settings,
    store: DocumentStore | None,
    stats: RegistrationStats | None = None,
    limit: int | None = None,
) -> RegistrationStats:
    """Register files in batches. `limit` caps how many PDF files are considered."""
    stats = stats or RegistrationStats()
    if limit is not None:
        paths = islice(paths, limit)
    for batch in _batched(paths, settings.register_batch_size):
        stats.discovered += len(batch)
        _register_batch(conn, batch, settings, store, stats)
        log.info("registration progress", extra=stats.as_dict())
    return stats


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def mtime_utc(st_mtime: float) -> datetime:
    """File mtime as an aware UTC datetime. Unlike datetime.fromtimestamp, this also works for
    dates before 1970 on Windows (fromtimestamp raises OSError there)."""
    return _EPOCH + timedelta(seconds=st_mtime)


def _skip(stats: RegistrationStats, path: Path, message: str) -> None:
    """A file that cannot be registered: counted, kept in the error list and always logged."""
    stats.unreadable += 1
    stats.add_error(str(path), message)
    log.warning("file not registered", extra={"path": str(path), "error": message})


def _register_batch(
    conn: psycopg.Connection,
    batch: list[Path],
    settings: Settings,
    store: DocumentStore | None,
    stats: RegistrationStats,
) -> None:
    # 1. Per-file checks. Any problem with one file is isolated to that file.
    infos: list[_FileInfo] = []
    seen_keys: set[str] = set()
    for p in batch:
        try:
            key = _source_key(p)
            key.encode("utf-8")  # the database stores UTF-8: reject undecodable names here
            if key in seen_keys:  # same file listed twice in one batch: handle it once
                stats.already_known += 1
                continue
            seen_keys.add(key)
            st = p.stat()
            infos.append(_FileInfo(path=p, key=key, size=st.st_size, mtime=mtime_utc(st.st_mtime)))
        except (OSError, ValueError, OverflowError) as e:  # UnicodeEncodeError is a ValueError
            _skip(stats, p, f"cannot read file: {type(e).__name__}: {e}")
    if not infos:
        return

    # 2. Resume: skip files whose current registration has the same size and mtime.
    known = {
        r["source_path"]: r
        for r in conn.execute(
            """
            SELECT s.source_path, s.file_size_bytes, s.file_mtime, d.sha256
            FROM document_sources s JOIN documents d ON d.id = s.document_id
            WHERE s.path_hash IN (SELECT md5(x) FROM unnest(%s::text[]) AS x)
              AND s.superseded_at IS NULL
            """,
            ([i.key for i in infos],),
        ).fetchall()
    }
    todo: list[_FileInfo] = []
    unchanged: list[str] = []
    for i in infos:
        k = known.get(i.key)
        if k and k["file_size_bytes"] == i.size and k["file_mtime"] == i.mtime:
            unchanged.append(i.key)
        else:
            todo.append(i)
    stats.already_known += len(unchanged)

    # 3. Validate cheaply, hash (streaming), copy valid PDFs into the store - outside any
    #    transaction, so slow disk work never holds database locks.
    ready: list[_FileInfo] = []
    for i in todo:
        try:
            validate_pdf(i.path, settings.max_file_size_bytes)
        except PDFValidationError as e:
            if e.code == "not_found":
                _skip(stats, i.path, str(e))
                continue
            i.error_code, i.error_message = e.code, str(e)
        try:
            i.sha256 = sha256_file(i.path)
            if i.error_code is None and store is not None:
                i.storage_path = str(store.put(i.path, i.sha256))
        except OSError as e:
            _skip(stats, i.path, f"cannot read or store file: {e}")
            continue
        ready.append(i)

    # 4. One transaction per batch. Rows are written in sorted order (sha256 / path) so two
    #    concurrent registration runs lock rows in the same order and cannot deadlock.
    ready.sort(key=lambda i: i.key)
    with conn.transaction():
        if unchanged:
            conn.execute(
                """
                UPDATE document_sources SET last_seen_at = now()
                WHERE path_hash IN (SELECT md5(x) FROM unnest(%s::text[]) AS x)
                  AND superseded_at IS NULL
                """,
                (sorted(unchanged),),
            )
        if not ready:
            return
        # First occurrence of each hash in this batch represents it.
        firsts: dict[str, _FileInfo] = {}
        for i in ready:
            firsts.setdefault(i.sha256, i)
        reps = sorted(firsts.values(), key=lambda r: r.sha256)
        inserted = conn.execute(
            """
            INSERT INTO documents (sha256, original_filename, file_size_bytes, storage_path,
                                   status, extraction_status, error_code, error_message)
            SELECT s, f, z, sp,
                   CASE WHEN ec IS NULL THEN 'pending' ELSE 'failed' END,
                   CASE WHEN ec IS NULL THEN 'pending' ELSE 'failed' END,
                   ec, em
            FROM unnest(%s::text[], %s::text[], %s::bigint[], %s::text[], %s::text[], %s::text[])
                 AS t(s, f, z, sp, ec, em)
            ON CONFLICT (sha256) DO NOTHING
            RETURNING id, sha256, status
            """,
            (
                [r.sha256 for r in reps],
                [r.path.name for r in reps],
                [r.size for r in reps],
                [r.storage_path for r in reps],
                [r.error_code for r in reps],
                [r.error_message for r in reps],
            ),
        ).fetchall()
        new_ids = {r["sha256"]: r["id"] for r in inserted}
        all_ids = {
            r["sha256"]: r["id"]
            for r in conn.execute(
                "SELECT id, sha256 FROM documents WHERE sha256 = ANY(%s)", ([r.sha256 for r in reps],)
            ).fetchall()
        }
        doc_ids = [all_ids[i.sha256] for i in ready]
        keys = [i.key for i in ready]
        # Content at a path changed: keep the old (path, document) row as history.
        conn.execute(
            """
            UPDATE document_sources s SET superseded_at = now()
            FROM unnest(%s::text[], %s::bigint[]) AS u(p, d)
            WHERE s.path_hash = md5(u.p) AND s.superseded_at IS NULL AND s.document_id <> u.d
            """,
            (keys, doc_ids),
        )
        conn.execute(
            """
            INSERT INTO document_sources (document_id, source_path, file_size_bytes, file_mtime)
            SELECT * FROM unnest(%s::bigint[], %s::text[], %s::bigint[], %s::timestamptz[])
            ON CONFLICT (path_hash, document_id) DO UPDATE
            SET file_size_bytes = EXCLUDED.file_size_bytes, file_mtime = EXCLUDED.file_mtime,
                last_seen_at = now(), superseded_at = NULL
            """,
            (doc_ids, keys, [i.size for i in ready], [i.mtime for i in ready]),
        )
        to_queue = [new_ids[r.sha256] for r in reps if r.sha256 in new_ids and r.error_code is None]
        stats.jobs_created += jobs.enqueue(conn, to_queue, settings.job_max_attempts)

    for i in ready:
        k = known.get(i.key)
        if k is not None and k["sha256"] == i.sha256:
            stats.already_known += 1  # same path, same content, only metadata changed
        elif firsts[i.sha256] is i and i.sha256 in new_ids:
            if i.error_code is None:
                stats.registered += 1
            else:
                stats.invalid += 1
                stats.add_error(str(i.path), f"{i.error_code}: {i.error_message}")
                log.warning(
                    "invalid PDF registered as failed",
                    extra={"path": str(i.path), "error_code": i.error_code},
                )
        else:
            stats.duplicates += 1
