"""Integration regression tests for findings of the independent B2 review (need the DB)."""

import pytest

from docintel import jobs
from docintel.cli import reprocess_documents
from docintel.db import connect
from docintel.embeddings import FakeEmbedder
from docintel.registration import register_paths
from docintel.worker import Worker

pytestmark = pytest.mark.integration


def drain(settings, embedder=None, max_jobs=None):
    return Worker(settings, worker_id="t", embedder=embedder or FakeEmbedder(384)).run(
        exit_when_empty=True, max_jobs=max_jobs)


# R5: a path whose content changed keeps its history; A -> B -> A flips back cleanly.
def test_path_history_survives_content_flip(conn, db_settings, tmp_path, pdf_maker):
    p = tmp_path / "flip.pdf"
    pdf_maker(p, [["version A"]])
    register_paths(conn, [p], db_settings, None)
    pdf_maker(p, [["version B, different"]])
    register_paths(conn, [p], db_settings, None)
    pdf_maker(p, [["version A"]])  # back to A (bytes may differ: reportlab stamps dates)
    stats = register_paths(conn, [p], db_settings, None)
    current = conn.execute(
        "SELECT document_id FROM document_sources WHERE superseded_at IS NULL").fetchall()
    assert len(current) == 1  # never two current documents for one path
    total = conn.execute("SELECT count(*) AS n FROM document_sources").fetchone()["n"]
    assert total == conn.execute("SELECT count(*) AS n FROM documents").fetchone()["n"]
    assert stats.unreadable == 0


# R17: very long paths are indexed through md5(path), not the raw text.
def test_very_long_source_path_is_accepted(conn):
    d = conn.execute(
        "INSERT INTO documents (sha256, original_filename, file_size_bytes) VALUES (%s, 'x.pdf', 1) RETURNING id",
        ("c" * 64,),
    ).fetchone()["id"]
    long_path = "C:\\" + "\\".join(["very_long_folder_name_" + str(i) for i in range(400)]) + "\\x.pdf"
    assert len(long_path) > 8000
    conn.execute(
        "INSERT INTO document_sources (document_id, source_path, file_size_bytes) VALUES (%s, %s, 1)",
        (d, long_path),
    )


# R6: the worker never marks a document completed if its extraction was reset mid-job.
class ResettingEmbedder(FakeEmbedder):
    """Simulates `reprocess` committing while the job is in its embedding stage."""

    def __init__(self, settings):
        super().__init__(384)
        self.settings, self.done = settings, False

    def embed_documents(self, texts):
        if not self.done:
            self.done = True
            with connect(self.settings) as other:
                other.execute("UPDATE documents SET extraction_status = 'pending'")
        return super().embed_documents(texts)


def test_completion_refused_after_concurrent_reset(conn, db_settings, multipage_pdf):
    register_paths(conn, [multipage_pdf], db_settings, None)
    ws = drain(db_settings, ResettingEmbedder(db_settings), max_jobs=1)
    assert ws.retried == 1 and ws.succeeded == 0
    doc = conn.execute("SELECT status, error_code FROM documents").fetchone()
    assert doc == {"status": "pending", "error_code": "ExtractionReset"}
    assert drain(db_settings).succeeded == 1  # retry re-extracts and completes
    assert conn.execute("SELECT extraction_status, status FROM documents").fetchone() == {
        "extraction_status": "completed", "status": "completed"}


# R6: reprocess of a queued job locks it first; the worker then re-extracts.
def test_reprocess_queued_job_then_worker_reextracts(conn, db_settings, multipage_pdf):
    register_paths(conn, [multipage_pdf], db_settings, None)
    drain(db_settings)
    out = reprocess_documents(conn, [1], [], 3)
    assert out["documents_reset"] == [1] and out["jobs_created"] == 1
    out2 = reprocess_documents(conn, [1], [], 3)  # already queued: reset again, no 2nd job
    assert out2["jobs_created"] == 0
    assert drain(db_settings).succeeded == 1
    assert conn.execute("SELECT extraction_status FROM documents").fetchone()["extraction_status"] == "completed"


# R14: sha256 lookups are case-insensitive for the user and report unknown ids.
def test_reprocess_by_uppercase_sha_and_unknown_id(conn, db_settings, multipage_pdf):
    register_paths(conn, [multipage_pdf], db_settings, None)
    drain(db_settings)
    sha = conn.execute("SELECT sha256 FROM documents").fetchone()["sha256"]
    out = reprocess_documents(conn, [999], [sha.upper()], 3)
    assert out["documents_reset"] == [1] and out["not_found"] == [999]


# R9: an old failed job is not revived after a newer job for the document succeeded.
def test_requeue_ignores_failures_superseded_by_success(conn, db_settings, multipage_pdf):
    register_paths(conn, [multipage_pdf], db_settings, None)
    [job] = jobs.claim(conn, "w", 1, 60)
    with conn.transaction():
        jobs.record_failure(conn, job, "X", "x", permanent=True, retry_base_s=0, retry_max_s=0)
    reprocess_documents(conn, [job.document_id], [], 3)
    assert drain(db_settings).succeeded == 1
    assert jobs.requeue_failed_ids(conn) == []
    assert jobs.requeue_failed_ids(conn, [job.id]) == []
    assert conn.execute("SELECT status FROM documents").fetchone()["status"] == "completed"
