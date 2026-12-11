"""PostgreSQL-backed job queue (AD-20). No Redis, no Celery.

Lifecycle of an ingestion job:

    queued --claim--> running --success--> succeeded
                         |--permanent error (bad PDF)--> failed
                         |--transient error, attempts < max--> queued (available_at = now + backoff)
                         |--transient error, attempts = max--> failed
                         |--lease expired (worker died/hung)--> queued, or failed if attempts = max
                         '--graceful shutdown before work started--> queued (attempt not counted)

Concurrency: claim uses SELECT ... FOR UPDATE SKIP LOCKED, so concurrent workers never
receive the same job. Every write a worker makes for a job first "fences" on the job row
(id + locked_by + status='running'); a worker whose lease expired and whose job was handed
to someone else can therefore not overwrite the new owner's results.
"""

import json
import logging
import random
from dataclasses import dataclass
from datetime import datetime

import psycopg
from psycopg.types.json import Jsonb

log = logging.getLogger(__name__)

_MAX_ERROR_CHARS = 2000


class LeaseLost(RuntimeError):
    """This worker no longer owns the job (lease expired and it was recovered)."""


@dataclass(frozen=True)
class Job:
    id: int
    document_id: int
    job_type: str
    attempts: int
    max_attempts: int
    locked_by: str


def enqueue(conn: psycopg.Connection, document_ids: list[int], max_attempts: int) -> int:
    """Create one queued job per document unless one is already queued/running. Returns jobs created."""
    if not document_ids:
        return 0
    cur = conn.execute(
        """
        INSERT INTO ingestion_jobs (document_id, max_attempts)
        SELECT d, %s FROM unnest(%s::bigint[]) AS d
        ON CONFLICT DO NOTHING
        """,
        (max_attempts, document_ids),
    )
    return cur.rowcount


def claim(conn: psycopg.Connection, worker_id: str, limit: int, lease_s: int) -> list[Job]:
    """Atomically take up to `limit` due jobs. Safe with any number of concurrent workers."""
    rows = conn.execute(
        """
        WITH next AS (
            SELECT id FROM ingestion_jobs
            WHERE status = 'queued' AND available_at <= now() AND attempts < max_attempts
            ORDER BY priority DESC, available_at, id
            LIMIT %s
            FOR UPDATE SKIP LOCKED
        )
        UPDATE ingestion_jobs j
        SET status = 'running', attempts = j.attempts + 1, locked_by = %s,
            locked_at = now(), started_at = now(),
            lease_expires_at = now() + make_interval(secs => %s)
        FROM next WHERE j.id = next.id
        RETURNING j.id, j.document_id, j.job_type, j.attempts, j.max_attempts, j.locked_by
        """,
        (limit, worker_id, lease_s),
    ).fetchall()
    return [Job(**r) for r in sorted(rows, key=lambda r: r["id"])]


def fence(conn: psycopg.Connection, job: Job, lease_s: int) -> None:
    """Confirm ownership and extend the lease. Call inside each write transaction."""
    cur = conn.execute(
        """
        UPDATE ingestion_jobs SET lease_expires_at = now() + make_interval(secs => %s)
        WHERE id = %s AND locked_by = %s AND status = 'running'
        """,
        (lease_s, job.id, job.locked_by),
    )
    if cur.rowcount != 1:
        raise LeaseLost(f"job {job.id} is no longer owned by {job.locked_by}")


def mark_succeeded(conn: psycopg.Connection, job: Job) -> None:
    cur = conn.execute(
        """
        UPDATE ingestion_jobs
        SET status = 'succeeded', completed_at = now(), locked_by = NULL, locked_at = NULL,
            lease_expires_at = NULL, last_error = NULL, error_code = NULL
        WHERE id = %s AND locked_by = %s AND status = 'running'
        """,
        (job.id, job.locked_by),
    )
    if cur.rowcount != 1:
        raise LeaseLost(f"job {job.id} is no longer owned by {job.locked_by}")


def backoff_seconds(attempt: int, base: float, cap: float, rng: random.Random | None = None) -> float:
    """Exponential backoff with +-20% jitter: base, 2*base, 4*base, ... capped at `cap`."""
    delay = min(cap, base * (2 ** max(0, attempt - 1)))
    jitter = (rng or random).uniform(0.8, 1.2)
    return min(cap, delay * jitter)


def _history_entry(job: Job, code: str, message: str) -> Jsonb:
    return Jsonb(
        [
            {
                "attempt": job.attempts,
                "at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "worker": job.locked_by,
                "code": code,
                "message": message[:_MAX_ERROR_CHARS],
            }
        ]
    )


def record_failure(
    conn: psycopg.Connection,
    job: Job,
    code: str,
    message: str,
    *,
    permanent: bool,
    retry_base_s: float,
    retry_max_s: float,
) -> str:
    """Retry later or fail for good. Returns the job's new status ('queued' or 'failed').

    Must run inside a transaction; also updates the document so failures are never silent.
    """
    final = permanent or job.attempts >= job.max_attempts
    delay = 0.0 if final else backoff_seconds(job.attempts, retry_base_s, retry_max_s)
    cur = conn.execute(
        """
        UPDATE ingestion_jobs
        SET status = %(status)s,
            available_at = now() + make_interval(secs => %(delay)s),
            completed_at = CASE WHEN %(final)s THEN now() END,
            locked_by = NULL, locked_at = NULL, lease_expires_at = NULL,
            last_error = %(message)s, error_code = %(code)s,
            error_history = error_history || %(entry)s
        WHERE id = %(id)s AND locked_by = %(owner)s AND status = 'running'
        """,
        {
            "status": "failed" if final else "queued",
            "delay": delay,
            "final": final,
            "message": message[:_MAX_ERROR_CHARS],
            "code": code,
            "entry": _history_entry(job, code, message),
            "id": job.id,
            "owner": job.locked_by,
        },
    )
    if cur.rowcount != 1:
        raise LeaseLost(f"job {job.id} is no longer owned by {job.locked_by}")
    conn.execute(
        """
        UPDATE documents
        SET status = %s, error_code = %s, error_message = %s
        WHERE id = %s
        """,
        ("failed" if final else "pending", code, message[:_MAX_ERROR_CHARS], job.document_id),
    )
    return "failed" if final else "queued"


def release(conn: psycopg.Connection, job: Job) -> None:
    """Hand back a claimed job that was never started (graceful shutdown): attempt not counted."""
    conn.execute(
        """
        UPDATE ingestion_jobs
        SET status = 'queued', attempts = attempts - 1, locked_by = NULL, locked_at = NULL,
            lease_expires_at = NULL, started_at = NULL
        WHERE id = %s AND locked_by = %s AND status = 'running'
        """,
        (job.id, job.locked_by),
    )


def recover_expired(conn: psycopg.Connection) -> list[dict]:
    """Requeue (or fail, if out of attempts) running jobs whose lease expired."""
    with conn.transaction():
        rows = conn.execute(
            """
            UPDATE ingestion_jobs
            SET status = CASE WHEN attempts >= max_attempts THEN 'failed' ELSE 'queued' END,
                completed_at = CASE WHEN attempts >= max_attempts THEN now() END,
                available_at = now(),
                last_error = 'lease expired: worker stopped or exceeded the job timeout',
                error_code = 'lease_expired',
                error_history = error_history || jsonb_build_array(jsonb_build_object(
                    'attempt', attempts, 'at', now(), 'worker', locked_by,
                    'code', 'lease_expired', 'message', 'lease expired')),
                locked_by = NULL, locked_at = NULL, lease_expires_at = NULL
            WHERE status = 'running' AND lease_expires_at < now()
            RETURNING id, document_id, status
            """
        ).fetchall()
        failed_docs = [r["document_id"] for r in rows if r["status"] == "failed"]
        requeued_docs = [r["document_id"] for r in rows if r["status"] == "queued"]
        if requeued_docs:
            conn.execute(
                "UPDATE documents SET status = 'pending' WHERE id = ANY(%s::bigint[])",
                (requeued_docs,),
            )
        if failed_docs:
            conn.execute(
                """
                UPDATE documents SET status = 'failed', error_code = 'lease_expired',
                    error_message = 'job ran out of attempts after lease expiry'
                WHERE id = ANY(%s)
                """,
                (failed_docs,),
            )
    for r in rows:
        log.warning("recovered expired job", extra={"job_id": r["id"], "new_status": r["status"]})
    return rows


def requeue_failed_ids(conn: psycopg.Connection, job_ids: list[int] | None = None) -> list[int]:
    """Give failed jobs a fresh set of attempts; returns the ids requeued.

    Only a document's NEWEST job is eligible, and only if it failed: an old failure is not
    revived after a later job for the same document succeeded or is still active.
    """
    with conn.transaction():
        rows = conn.execute(
            """
            UPDATE ingestion_jobs
            SET status = 'queued', attempts = 0, available_at = now(), completed_at = NULL
            WHERE status = 'failed' AND (%(ids)s::bigint[] IS NULL OR id = ANY(%(ids)s::bigint[]))
              AND id IN (
                  SELECT DISTINCT ON (document_id, job_type) id FROM ingestion_jobs
                  ORDER BY document_id, job_type, id DESC)
            RETURNING id, document_id
            """,
            {"ids": job_ids},
        ).fetchall()
        doc_ids = sorted({r["document_id"] for r in rows})
        if doc_ids:
            conn.execute(
                "UPDATE documents SET status = 'pending' WHERE id = ANY(%s::bigint[])", (doc_ids,)
            )
    return sorted(r["id"] for r in rows)


def requeue_failed(conn: psycopg.Connection, job_ids: list[int] | None = None) -> int:
    return len(requeue_failed_ids(conn, job_ids))


def queue_counts(conn: psycopg.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT status, count(*) AS n FROM ingestion_jobs GROUP BY status").fetchall()
    counts = {s: 0 for s in ("queued", "running", "succeeded", "failed", "cancelled")}
    counts.update({r["status"]: r["n"] for r in rows})
    return counts


def has_pending_work(conn: psycopg.Connection) -> bool:
    row = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM ingestion_jobs WHERE status IN ('queued', 'running')) AS x"
    ).fetchone()
    return bool(row["x"])


def failed_jobs(conn: psycopg.Connection, limit: int = 50) -> list[dict]:
    return conn.execute(
        """
        SELECT j.id AS job_id, j.document_id, d.original_filename, j.attempts, j.max_attempts,
               j.error_code, j.last_error, j.completed_at, j.error_history
        FROM ingestion_jobs j JOIN documents d ON d.id = j.document_id
        WHERE j.status = 'failed'
        ORDER BY j.completed_at DESC NULLS LAST, j.id DESC
        LIMIT %s
        """,
        (limit,),
    ).fetchall()


def to_json(rows: list[dict]) -> str:
    return json.dumps(rows, default=str, indent=2)
