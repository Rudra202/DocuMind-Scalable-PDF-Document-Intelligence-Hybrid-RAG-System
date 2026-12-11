"""Integration: PostgreSQL job queue - claiming, concurrency, retries, recovery, fencing."""

import threading

import pytest

from docintel import jobs
from docintel.db import connect

pytestmark = pytest.mark.integration


def make_jobs(conn, n, max_attempts=3) -> list[int]:
    ids = []
    for i in range(n):
        d = conn.execute(
            "INSERT INTO documents (sha256, original_filename, file_size_bytes) VALUES (%s, 'f.pdf', 1) RETURNING id",
            (f"{i:064x}",),
        ).fetchone()["id"]
        ids.append(d)
    jobs.enqueue(conn, ids, max_attempts)
    return ids


def job_row(conn, job_id):
    return conn.execute("SELECT * FROM ingestion_jobs WHERE id = %s", (job_id,)).fetchone()


def test_claim_marks_running_and_counts_attempt(conn):
    make_jobs(conn, 1)
    [job] = jobs.claim(conn, "w1", 5, lease_s=60)
    row = job_row(conn, job.id)
    assert row["status"] == "running" and row["attempts"] == 1 and row["locked_by"] == "w1"
    assert row["lease_expires_at"] > row["locked_at"]
    assert jobs.claim(conn, "w2", 5, lease_s=60) == []  # nothing else to take


def test_enqueue_is_idempotent(conn):
    ids = make_jobs(conn, 3)
    assert jobs.enqueue(conn, ids, 3) == 0  # already queued: no duplicates
    assert jobs.queue_counts(conn)["queued"] == 3


def test_concurrent_workers_never_share_a_job(conn, db_settings):
    make_jobs(conn, 40)
    claimed: dict[str, list[int]] = {}
    barrier = threading.Barrier(4)

    def worker(name):
        c = connect(db_settings)
        mine = []
        barrier.wait()
        while got := jobs.claim(c, name, 3, lease_s=60):
            mine += [j.id for j in got]
        claimed[name] = mine
        c.close()

    threads = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    all_ids = [j for ids in claimed.values() for j in ids]
    assert len(all_ids) == 40
    assert len(set(all_ids)) == 40  # no job claimed twice
    assert sum(1 for ids in claimed.values() if ids) >= 2  # work was actually shared


def test_transient_failure_retries_with_backoff(conn):
    make_jobs(conn, 1)
    [job] = jobs.claim(conn, "w1", 1, 60)
    with conn.transaction():
        status = jobs.record_failure(conn, job, "OSError", "disk hiccup", permanent=False,
                                     retry_base_s=30, retry_max_s=3600)
    assert status == "queued"
    row = job_row(conn, job.id)
    assert row["locked_by"] is None and row["last_error"] == "disk hiccup"
    assert len(row["error_history"]) == 1 and row["error_history"][0]["code"] == "OSError"
    delay = conn.execute("SELECT extract(epoch FROM available_at - now()) AS s FROM ingestion_jobs").fetchone()["s"]
    assert 20 < delay < 40  # 30 s +-20 %
    assert jobs.claim(conn, "w1", 1, 60) == []  # not due yet
    doc = conn.execute("SELECT status, error_code FROM documents").fetchone()
    assert doc["status"] == "pending" and doc["error_code"] == "OSError"


def test_max_attempts_then_failed_and_inspectable(conn):
    make_jobs(conn, 1, max_attempts=2)
    for attempt in (1, 2):
        [job] = jobs.claim(conn, "w1", 1, 60)
        assert job.attempts == attempt
        with conn.transaction():
            status = jobs.record_failure(conn, job, "RuntimeError", f"boom {attempt}",
                                         permanent=False, retry_base_s=0, retry_max_s=0)
    assert status == "failed"
    assert jobs.claim(conn, "w1", 1, 60) == []
    [failed] = jobs.failed_jobs(conn)
    assert failed["attempts"] == 2 and failed["error_code"] == "RuntimeError"
    assert [h["message"] for h in failed["error_history"]] == ["boom 1", "boom 2"]
    assert conn.execute("SELECT status FROM documents").fetchone()["status"] == "failed"


def test_permanent_failure_is_not_retried(conn):
    make_jobs(conn, 1, max_attempts=5)
    [job] = jobs.claim(conn, "w1", 1, 60)
    with conn.transaction():
        assert jobs.record_failure(conn, job, "corrupt", "bad pdf", permanent=True,
                                   retry_base_s=0, retry_max_s=0) == "failed"
    assert job_row(conn, job.id)["attempts"] == 1


def test_requeue_failed(conn):
    make_jobs(conn, 1, max_attempts=1)
    [job] = jobs.claim(conn, "w1", 1, 60)
    with conn.transaction():
        jobs.record_failure(conn, job, "X", "x", permanent=True, retry_base_s=0, retry_max_s=0)
    assert jobs.requeue_failed(conn) == 1
    [again] = jobs.claim(conn, "w1", 1, 60)
    assert again.id == job.id and again.attempts == 1
    assert conn.execute("SELECT status FROM documents").fetchone()["status"] == "pending"


def test_expired_lease_is_recovered(conn):
    make_jobs(conn, 2, max_attempts=1)
    j1, j2 = jobs.claim(conn, "dead-worker", 2, 60)
    conn.execute("UPDATE ingestion_jobs SET max_attempts = 2 WHERE id = %s", (j1.id,))
    conn.execute("UPDATE ingestion_jobs SET lease_expires_at = now() - interval '1 second'")
    recovered = {r["id"]: r["status"] for r in jobs.recover_expired(conn)}
    assert recovered == {j1.id: "queued", j2.id: "failed"}  # j2 had no attempts left
    assert job_row(conn, j1.id)["error_code"] == "lease_expired"
    assert conn.execute("SELECT status FROM documents WHERE id = %s", (j2.document_id,)).fetchone()["status"] == "failed"
    assert jobs.recover_expired(conn) == []  # nothing left to recover


def test_lease_lost_worker_cannot_write(conn):
    make_jobs(conn, 1)
    [old] = jobs.claim(conn, "slow-worker", 1, 60)
    conn.execute("UPDATE ingestion_jobs SET lease_expires_at = now() - interval '1 second'")
    jobs.recover_expired(conn)
    [new] = jobs.claim(conn, "new-worker", 1, 60)
    assert new.id == old.id and new.attempts == 2
    with pytest.raises(jobs.LeaseLost):
        with conn.transaction():
            jobs.fence(conn, old, 60)
    with pytest.raises(jobs.LeaseLost):
        with conn.transaction():
            jobs.mark_succeeded(conn, old)
    with conn.transaction():
        jobs.mark_succeeded(conn, new)
    assert job_row(conn, new.id)["status"] == "succeeded"


def test_release_returns_unstarted_job_without_spending_an_attempt(conn):
    make_jobs(conn, 1)
    [job] = jobs.claim(conn, "w1", 1, 60)
    jobs.release(conn, job)
    row = job_row(conn, job.id)
    assert row["status"] == "queued" and row["attempts"] == 0 and row["locked_by"] is None


def test_claim_order_priority_then_age(conn):
    make_jobs(conn, 3)
    conn.execute("UPDATE ingestion_jobs SET priority = 5 WHERE id = 3")
    got = [jobs.claim(conn, "w", 1, 60)[0].id for _ in range(3)]
    assert got == [3, 1, 2]
