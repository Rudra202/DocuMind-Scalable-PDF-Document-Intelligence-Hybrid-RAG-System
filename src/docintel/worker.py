"""Ingestion workers: independent OS processes pulling jobs from PostgreSQL.

Each process loads its own embedding model (with a fixed thread count), holds one
database connection, and loops: recover expired leases -> claim -> process -> repeat.
fastembed's built-in `parallel=` mode is NOT used: it stalls on Windows (measured, §9).

Graceful shutdown: Ctrl+C / SIGTERM / SIGBREAK set a stop flag. The current job finishes
(or its unstarted claimed jobs are released without spending an attempt), then the
process exits. A process that dies abruptly leaves a running job whose lease expires;
any worker then recovers it.
"""

import logging
import multiprocessing as mp
import os
import signal
import socket
import threading
import time
import traceback
from dataclasses import dataclass

import psycopg

from docintel import jobs
from docintel.config import Settings
from docintel.db import ReconnectingConnection, connection
from docintel.embeddings import create_embedder
from docintel.extraction import PDFValidationError
from docintel.logging_setup import setup_logging
from docintel.ocr import create_ocr_engine
from docintel.processing import fail_permanently, process_job

log = logging.getLogger(__name__)

RECOVER_EVERY_S = 60.0
_UNSET = object()  # "create the OCR engine from settings"
DB_RETRY_LIMIT = 10  # consecutive connection failures (~10 min with backoff) before giving up


@dataclass
class WorkerStats:
    succeeded: int = 0
    failed: int = 0
    retried: int = 0
    lease_lost: int = 0
    chunks_embedded: int = 0
    embed_s: float = 0.0


class Worker:
    def __init__(
        self,
        settings: Settings,
        worker_id: str | None = None,
        threads: int | None = None,
        embedder=None,
        stop_event: threading.Event | None = None,
        ocr_engine=_UNSET,
    ) -> None:
        self.settings = settings
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
        self.threads = threads
        self._embedder = embedder
        self._ocr_engine = ocr_engine
        self.stop_event = stop_event or threading.Event()
        self.stats = WorkerStats()
        self._db = ReconnectingConnection(settings)

    @property
    def embedder(self):
        if self._embedder is None:
            self._embedder = create_embedder(self.settings, threads=self.threads)
            log.info("embedder loaded", extra={"worker": self.worker_id,
                                               "model": self._embedder.model_name,
                                               "real": self._embedder.is_real,
                                               "threads": self.threads})
        return self._embedder

    @property
    def ocr_engine(self):
        if self._ocr_engine is _UNSET:
            self._ocr_engine = create_ocr_engine(self.settings)
            log.info("ocr engine", extra={"worker": self.worker_id,
                                          "command": None if self._ocr_engine is None
                                          else " ".join(self._ocr_engine.command)})
        return self._ocr_engine

    def run(self, exit_when_empty: bool = False, max_jobs: int | None = None) -> WorkerStats:
        processed = 0
        last_recover = 0.0
        db_failures = 0
        try:
            _ = self.embedder  # load the model before claiming work
            while not self.stop_event.is_set():
                try:
                    conn = self._db.get()
                    if time.monotonic() - last_recover > RECOVER_EVERY_S:
                        jobs.recover_expired(conn)
                        last_recover = time.monotonic()
                    limit = self.settings.job_claim_batch
                    if max_jobs is not None:
                        limit = min(limit, max_jobs - processed)
                    claimed = jobs.claim(conn, self.worker_id, limit, self.settings.job_lease_s)
                    idle_and_done = not claimed and exit_when_empty and not jobs.has_pending_work(conn)
                    db_failures = 0
                except psycopg.OperationalError as e:
                    # Database restarting / connection dropped: keep the process, retry with
                    # backoff. A claim that was cut off mid-flight is recovered via its lease.
                    db_failures += 1
                    if db_failures > DB_RETRY_LIMIT:
                        raise
                    wait = min(60.0, 2.0 ** db_failures)
                    log.warning("database unavailable; retrying",
                                extra={"worker": self.worker_id, "error": str(e),
                                       "retry_in_s": wait, "failures": db_failures})
                    self._db.close()
                    self._sleep(wait)
                    continue
                if not claimed:
                    if idle_and_done:
                        break
                    self._sleep(self.settings.worker_poll_s)
                    continue
                for i, job in enumerate(claimed):
                    if self.stop_event.is_set():
                        self._release_all(claimed[i:])
                        break
                    self.run_one(job)
                    processed += 1
                if max_jobs is not None and processed >= max_jobs:
                    break
        finally:
            self._db.close()
        log.info("worker stopped", extra={"worker": self.worker_id, **self.stats.__dict__})
        return self.stats

    def _sleep(self, seconds: float) -> None:
        """Wait in short slices: on Windows a signal handler only runs between slices."""
        end = time.monotonic() + seconds
        while not self.stop_event.is_set() and (left := end - time.monotonic()) > 0:
            self.stop_event.wait(min(0.5, left))

    def _release_all(self, unstarted: list[jobs.Job]) -> None:
        try:
            conn = self._db.get()
            for job in unstarted:
                jobs.release(conn, job)
        except psycopg.OperationalError as e:
            # Can't hand them back now; their leases expire and they are recovered.
            log.warning("could not release claimed jobs; lease expiry will recover them",
                        extra={"worker": self.worker_id, "error": str(e),
                               "job_ids": [j.id for j in unstarted]})
            self._db.close()

    def run_one(self, job: jobs.Job) -> None:
        ctx = {"worker": self.worker_id, "job_id": job.id, "document_id": job.document_id,
               "attempt": job.attempts}
        t0 = time.perf_counter()
        try:
            conn = self._db.get()
            result = process_job(conn, job, self.settings, self.embedder, self.ocr_engine)
        except psycopg.OperationalError as e:
            if not self._db.is_usable():
                # Connection lost mid-job: nothing half-written is committed (every write is
                # its own transaction); the lease expires and the job resumes where it stopped.
                self.stats.lease_lost += 1
                log.error("database connection lost during job; lease expiry will recover it",
                          extra={**ctx, "error": str(e)})
                self._db.close()
                return
            # Deadlock / serialization failure etc. (also OperationalError): normal retry.
            self._retry_later(job, e, ctx)
            return
        except jobs.LeaseLost as e:
            self.stats.lease_lost += 1
            log.warning("lease lost; result discarded", extra={**ctx, "error": str(e)})
            return
        except PDFValidationError as e:
            self.stats.failed += 1
            log.warning("invalid PDF; not retried", extra={**ctx, "error_code": e.code, "error": str(e)})
            self._safe(lambda c: fail_permanently(c, job, e), ctx)
            return
        except Exception as e:  # noqa: BLE001 - every other failure is retryable
            self._retry_later(job, e, ctx)
            return
        self.stats.succeeded += 1
        self.stats.chunks_embedded += result.embedded
        self.stats.embed_s += result.embed_s
        log.info("job succeeded", extra={**ctx, "pages": result.pages, "chunks": result.chunks,
                                         "ocr_pages": result.ocr_pages,
                                         "embedded": result.embedded,
                                         "extract_s": round(result.extract_s, 3),
                                         "embed_s": round(result.embed_s, 3),
                                         "total_s": round(time.perf_counter() - t0, 3)})

    def _retry_later(self, job: jobs.Job, e: Exception, ctx: dict) -> None:
        code = type(e).__name__
        message = f"{e}\n{traceback.format_exc(limit=5)}"
        new_status = self._safe(lambda c: _record(c, job, code, message, self.settings), ctx)
        if new_status == "failed":
            self.stats.failed += 1
        else:
            self.stats.retried += 1
        log.error("job error", extra={**ctx, "error_code": code, "error": str(e),
                                      "new_status": new_status})

    def _safe(self, fn, ctx):
        """Record a failure; if the database is unreachable, lease expiry will recover the job."""
        try:
            return fn(self._db.get())
        except jobs.LeaseLost:
            self.stats.lease_lost += 1
            log.warning("lease lost while recording failure", extra=ctx)
        except psycopg.Error as e:
            log.error("could not record failure; lease expiry will recover the job",
                      extra={**ctx, "error": str(e)})
        return None


def _record(conn, job, code, message, settings: Settings) -> str:
    with conn.transaction():
        return jobs.record_failure(conn, job, code, message, permanent=False,
                                   retry_base_s=settings.job_retry_base_s,
                                   retry_max_s=settings.job_retry_max_s)


# ---------------------------------------------------------------- multi-process runner

def _install_stop_handlers(stop: threading.Event) -> dict:
    """Route Ctrl+C / SIGTERM / SIGBREAK to `stop`. Returns the previous handlers."""

    def handler(signum, frame):  # noqa: ARG001
        if stop.is_set():
            # Second Ctrl+C: leave immediately. Running jobs are recovered via their leases.
            os._exit(130)
        stop.set()

    previous = {}
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                previous[sig] = signal.signal(sig, handler)
            except (ValueError, OSError):  # not the main thread, or unsupported
                pass
    return previous


def _restore_handlers(previous: dict) -> None:
    for sig, h in previous.items():
        try:
            signal.signal(sig, h)
        except (ValueError, OSError):
            pass


def watch_shared_stop(shared_stop, local_stop: threading.Event, poll_s: float = 0.5) -> threading.Thread:
    """Relay the parent's stop request to this process.

    Polls is_set() instead of blocking in shared_stop.wait(): a multiprocessing.Event counts
    blocked waiters, and set() then waits for every one of them to wake. A worker process that
    exits while its thread is blocked in wait() never wakes, so the parent's set() would hang
    forever (seen in the first integration run). is_set() registers no waiter.
    """

    def watch():
        while not local_stop.is_set():
            if shared_stop.is_set():
                local_stop.set()
                return
            time.sleep(poll_s)

    t = threading.Thread(target=watch, daemon=True, name="stop-watch")
    t.start()
    return t


def _process_main(settings: Settings, index: int, threads: int, exit_when_empty: bool,
                  shared_stop, log_level: str) -> None:
    setup_logging(log_level)
    local_stop = threading.Event()
    _install_stop_handlers(local_stop)
    watch_shared_stop(shared_stop, local_stop)
    worker_id = f"{socket.gethostname()}:{os.getpid()}:w{index}"
    Worker(settings, worker_id=worker_id, threads=threads, stop_event=local_stop).run(
        exit_when_empty=exit_when_empty
    )


def run_workers(settings: Settings, processes: int, threads: int, exit_when_empty: bool,
                log_level: str = "INFO", progress_every_s: float = 15.0) -> dict:
    """Start `processes` worker processes and report progress until they finish or Ctrl+C."""
    ctx = mp.get_context("spawn")
    shared_stop = ctx.Event()
    stop = threading.Event()
    previous = _install_stop_handlers(stop)
    procs = [
        ctx.Process(target=_process_main, name=f"docintel-worker-{i}",
                    args=(settings, i, threads, exit_when_empty, shared_stop, log_level))
        for i in range(processes)
    ]
    log.info("starting workers", extra={"processes": processes, "threads_per_process": threads})
    t0 = time.monotonic()
    try:
        with connection(settings) as conn:
            start = _progress(conn)
            for p in procs:
                p.start()
            last = 0.0
            while any(p.is_alive() for p in procs):
                if stop.is_set() and not shared_stop.is_set():
                    log.info("stop requested: finishing current jobs")
                    shared_stop.set()
                for p in procs:
                    p.join(timeout=0.5)
                if time.monotonic() - last >= progress_every_s:
                    _log_progress(conn, start, t0)
                    last = time.monotonic()
            summary = _log_progress(conn, start, t0)
    finally:
        shared_stop.set()  # never leave children running if the parent fails
        for p in procs:
            if p.pid is not None:
                p.join(timeout=30)
        _restore_handlers(previous)
    summary["exit_codes"] = [p.exitcode for p in procs]
    return summary


def _progress(conn, since=None) -> dict:
    """Cheap progress figures: scans only documents and jobs (thousands of rows), never the
    embeddings table (hundreds of thousands). Chunks count once their document completes."""
    row = conn.execute(
        """
        SELECT now() AS at, count(*) AS completed, coalesce(sum(chunk_count), 0) AS chunks
        FROM documents
        WHERE status = 'completed' AND (%s::timestamptz IS NULL OR processed_at >= %s::timestamptz)
        """,
        (since, since),
    ).fetchone()
    return {**row, **jobs.queue_counts(conn)}


def _log_progress(conn, start: dict, t0: float) -> dict:
    now = _progress(conn, since=start["at"])
    elapsed = max(time.monotonic() - t0, 1e-9)
    summary = {
        "elapsed_s": round(elapsed, 1),
        "queued": now["queued"], "running": now["running"],
        "succeeded": now["succeeded"], "failed": now["failed"],
        "documents_completed_this_run": now["completed"],
        "chunks_embedded_this_run": int(now["chunks"]),
        "chunks_per_s": round(int(now["chunks"]) / elapsed, 2),
    }
    log.info("progress", extra=summary)
    return summary
