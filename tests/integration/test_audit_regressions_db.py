"""Integration regression tests for bugs found in the B2 pre-integration audit."""

import os
import shutil

import pytest

from docintel import jobs, migrate
from docintel.cli import reprocess_documents
from docintel.db import connect
from docintel.embeddings import FakeEmbedder
from docintel.registration import register_paths
from docintel.storage import LocalFileStore
from docintel.worker import Worker

pytestmark = pytest.mark.integration


def drain(settings):
    return Worker(settings, worker_id="t", embedder=FakeEmbedder(384)).run(exit_when_empty=True)


# F1: the stored original keeps the document processable after the source folder is gone,
# even when the worker runs from another working directory.
def test_original_used_after_source_deleted_and_cwd_changed(conn, db_settings, multipage_pdf,
                                                            tmp_path, monkeypatch):
    src_dir = tmp_path / "incoming"
    src_dir.mkdir()
    src = shutil.copy(multipage_pdf, src_dir / "c.pdf")
    register_paths(conn, [src], db_settings, LocalFileStore(db_settings.originals_dir))
    stored = conn.execute("SELECT storage_path FROM documents").fetchone()["storage_path"]
    assert os.path.isabs(stored)
    shutil.rmtree(src_dir)
    monkeypatch.chdir(tmp_path.anchor)
    assert drain(db_settings).succeeded == 1
    assert conn.execute("SELECT status FROM documents").fetchone()["status"] == "completed"


# F2: a source file whose bytes changed (same size) must never be ingested under the old hash.
def test_changed_source_with_same_size_is_not_ingested(conn, db_settings, tmp_path, pdf_maker):
    p = pdf_maker(tmp_path / "x.pdf", [["original text"]])
    register_paths(conn, [p], db_settings, None)  # no stored copy
    data = bytearray(p.read_bytes())
    data[len(data) // 2] ^= 0x01  # same size, different bytes
    p.write_bytes(bytes(data))
    settings = db_settings.model_copy(update={"job_max_attempts": 1})
    conn.execute("UPDATE ingestion_jobs SET max_attempts = 1")
    ws = drain(settings)
    assert ws.succeeded == 0 and ws.failed == 1
    doc = conn.execute("SELECT status, error_code FROM documents").fetchone()
    assert doc == {"status": "failed", "error_code": "SourceMissing"}
    assert conn.execute("SELECT count(*) AS n FROM pages").fetchone()["n"] == 0


# F3: reprocess must not reset a document whose job is running.
def test_reprocess_skips_document_with_running_job(conn, db_settings, multipage_pdf):
    register_paths(conn, [multipage_pdf], db_settings, None)
    [job] = jobs.claim(conn, "busy-worker", 1, 60)
    out = reprocess_documents(conn, [job.document_id], [], 3)
    assert out == {"documents_reset": [], "jobs_created": 0, "skipped_running": [job.document_id],
                   "not_found": []}
    out = reprocess_documents(conn, [], [], 3)  # empty lists are typed explicitly
    assert out["documents_reset"] == []


# F5: a document whose job is requeued after lease expiry goes back to 'pending'.
def test_lease_recovery_resets_document_status(conn, db_settings, multipage_pdf):
    register_paths(conn, [multipage_pdf], db_settings, None)
    [job] = jobs.claim(conn, "dead", 1, 60)
    conn.execute("UPDATE documents SET status = 'processing'")
    conn.execute("UPDATE ingestion_jobs SET lease_expires_at = now() - interval '1 second'")
    jobs.recover_expired(conn)
    assert conn.execute("SELECT status FROM documents").fetchone()["status"] == "pending"


# F7: the same path listed twice in one batch must not abort the batch.
def test_same_path_twice_in_one_batch(conn, db_settings, multipage_pdf):
    stats = register_paths(conn, [multipage_pdf, multipage_pdf], db_settings, None)
    assert (stats.registered, stats.already_known, stats.duplicates) == (1, 1, 0)


# F8: a touched (same content, new mtime) file is already known, not a duplicate.
def test_touched_file_is_already_known(conn, db_settings, multipage_pdf):
    register_paths(conn, [multipage_pdf], db_settings, None)
    st = multipage_pdf.stat()
    os.utime(multipage_pdf, (st.st_atime, st.st_mtime + 100))
    stats = register_paths(conn, [multipage_pdf], db_settings, None)
    assert (stats.already_known, stats.duplicates, stats.registered) == (1, 0, 0)


# F11: migrate status is read-only.
def test_migrate_status_does_not_create_tables(db_settings, test_db_name):
    with connect(db_settings) as c:
        c.execute("CREATE SCHEMA IF NOT EXISTS audit_empty")
        try:
            c.execute("SET search_path TO audit_empty")
            assert all(not m["applied"] for m in migrate.status(c))
            assert c.execute("SELECT to_regclass('audit_empty.schema_migrations') AS r").fetchone()["r"] is None
        finally:
            c.execute("SET search_path TO public")
            c.execute("DROP SCHEMA audit_empty")
