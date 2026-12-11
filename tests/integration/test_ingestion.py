"""Integration: registration + worker processing against the real database.

Most tests use the FakeEmbedder (fast, deterministic, stored with is_real = false) because
they test pipeline mechanics, not retrieval quality. test_real_model_end_to_end uses the
real local model.
"""

import shutil

import numpy as np
import pytest

from docintel import jobs
from docintel.embeddings import FakeEmbedder
from docintel.registration import RegistrationStats, discover_pdfs, register_paths
from docintel.storage import LocalFileStore
from docintel.worker import Worker

pytestmark = pytest.mark.integration


def register(conn, settings, path, **kw) -> RegistrationStats:
    store = LocalFileStore(settings.originals_dir)
    return register_paths(conn, discover_pdfs(path), settings, store, **kw)


def drain(settings, embedder=None, max_jobs=None):
    w = Worker(settings, worker_id="test-worker", embedder=embedder or FakeEmbedder(384))
    return w.run(exit_when_empty=True, max_jobs=max_jobs)


def one(conn, sql, *params):
    return conn.execute(sql, params).fetchone()


def test_valid_multipage_pdf_end_to_end(conn, db_settings, multipage_pdf):
    stats = register(conn, db_settings, multipage_pdf)
    assert (stats.registered, stats.jobs_created) == (1, 1)
    ws = drain(db_settings)
    assert ws.succeeded == 1

    doc = one(conn, "SELECT * FROM documents")
    assert doc["status"] == "completed" and doc["extraction_status"] == "completed"
    assert doc["page_count"] == 3 and doc["ocr_status"] == "not_needed"
    assert doc["metadata"]["pdf"]["Title"] == "Supply Agreement"
    assert doc["storage_path"] and doc["storage_path"].endswith(f"{doc['sha256']}.pdf")
    pages = conn.execute("SELECT page_number, text FROM pages ORDER BY page_number").fetchall()
    assert [p["page_number"] for p in pages] == [1, 2, 3]
    assert "Late delivery penalty" in pages[1]["text"]
    chunks = conn.execute(
        "SELECT c.page_number, c.text, p.text AS page_text, c.char_start, c.char_end "
        "FROM chunks c JOIN pages p ON p.id = c.page_id ORDER BY chunk_index").fetchall()
    assert doc["chunk_count"] == len(chunks) == 3
    for c in chunks:  # provenance: each chunk maps back to exactly its page's text
        assert c["page_text"][c["char_start"]:c["char_end"]] == c["text"]
    emb = one(conn, "SELECT count(*) AS n, bool_and(NOT is_real) AS fake, min(vector_dims(embedding)) AS d FROM embeddings")
    assert emb["n"] == 3 and emb["fake"] and emb["d"] == 384
    assert one(conn, "SELECT status FROM ingestion_jobs")["status"] == "succeeded"


def test_duplicate_content_detected(conn, db_settings, multipage_pdf, tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    shutil.copy(multipage_pdf, folder / "a.pdf")
    shutil.copy(multipage_pdf, folder / "b_copy.pdf")
    stats = register(conn, db_settings, folder)
    assert (stats.registered, stats.duplicates, stats.jobs_created) == (1, 1, 1)
    assert one(conn, "SELECT count(*) AS n FROM documents")["n"] == 1
    assert one(conn, "SELECT count(*) AS n FROM document_sources")["n"] == 2  # both paths kept


@pytest.mark.parametrize(
    "kind,code", [("empty", "empty"), ("not_pdf", "not_pdf"), ("too_large", "too_large")]
)
def test_invalid_files_registered_as_failed_without_job(conn, db_settings, tmp_path, kind, code):
    p = tmp_path / f"{kind}.pdf"
    if kind == "empty":
        p.write_bytes(b"")
    elif kind == "not_pdf":
        p.write_text("plain text pretending to be a pdf")
    else:
        p.write_bytes(b"%PDF-1.4\n" + b"0" * (1024 * 1024 + 10))  # > 1 MB limit below
    settings = db_settings.model_copy(update={"max_file_size_mb": 1})
    stats = register(conn, settings, p)
    assert stats.invalid == 1 and stats.jobs_created == 0
    doc = one(conn, "SELECT status, error_code, error_message FROM documents")
    assert doc["status"] == "failed" and doc["error_code"] == code and doc["error_message"]
    assert one(conn, "SELECT count(*) AS n FROM ingestion_jobs")["n"] == 0


@pytest.mark.parametrize("kind", ["corrupt", "encrypted"])
def test_corrupt_and_encrypted_fail_permanently(conn, db_settings, tmp_path, corrupt_pdf, kind):
    if kind == "encrypted":
        from reportlab.lib import pdfencrypt
        from reportlab.pdfgen import canvas

        path = tmp_path / "locked.pdf"
        c = canvas.Canvas(str(path), encrypt=pdfencrypt.StandardEncryption("pw"))
        c.drawString(50, 800, "secret")
        c.showPage()
        c.save()
    else:
        path = corrupt_pdf
    register(conn, db_settings, path)
    ws = drain(db_settings)
    assert ws.failed == 1 and ws.retried == 0
    doc = one(conn, "SELECT status, extraction_status, error_code FROM documents")
    assert doc == {"status": "failed", "extraction_status": "failed", "error_code": kind}
    job = one(conn, "SELECT status, attempts, error_code FROM ingestion_jobs")
    assert job == {"status": "failed", "attempts": 1, "error_code": kind}  # not retried


def test_missing_file_is_reported_not_registered(conn, db_settings, tmp_path):
    stats = register_paths(conn, [tmp_path / "gone.pdf"], db_settings, None)
    assert stats.unreadable == 1 and stats.errors
    assert one(conn, "SELECT count(*) AS n FROM documents")["n"] == 0


def test_pdf_without_text_completes_and_is_flagged_for_ocr(conn, db_settings, tmp_path, pdf_maker):
    p = pdf_maker(tmp_path / "scan.pdf", [[], []])
    register(conn, db_settings, p)
    assert drain(db_settings).succeeded == 1
    doc = one(conn, "SELECT status, ocr_status, ocr_page_count, chunk_count, page_count FROM documents")
    assert doc == {"status": "completed", "ocr_status": "required", "ocr_page_count": 2,
                   "chunk_count": 0, "page_count": 2}
    assert one(conn, "SELECT count(*) AS n FROM pages WHERE status = 'ocr_required'")["n"] == 2


class FlakyEmbedder(FakeEmbedder):
    """Succeeds for the first `ok_calls` calls, then raises."""

    def __init__(self, ok_calls):
        super().__init__(384)
        self.ok_calls, self.calls, self.texts = ok_calls, 0, 0

    def embed_documents(self, texts):
        self.calls += 1
        if self.calls > self.ok_calls:
            raise RuntimeError("embedding crashed")
        self.texts += len(texts)
        return super().embed_documents(texts)


def test_partial_failure_keeps_work_and_resumes_without_recompute(conn, db_settings, tmp_path, pdf_maker):
    long_page = ["Sentence %d about invoices and deliveries for the long page." % i for i in range(40)]
    p = pdf_maker(tmp_path / "long.pdf", [long_page, long_page, long_page])
    settings = db_settings.model_copy(update={"embed_store_batch": 2, "chunk_size": 300,
                                              "chunk_overlap": 50})
    register(conn, settings, p)

    flaky = FlakyEmbedder(ok_calls=2)  # embeds 2 batches of 2, then crashes
    ws = drain(settings, flaky, max_jobs=1)
    assert ws.retried == 1
    total = one(conn, "SELECT count(*) AS n FROM chunks")["n"]
    assert total > 4
    assert one(conn, "SELECT count(*) AS n FROM embeddings")["n"] == 4  # partial work kept
    doc = one(conn, "SELECT status, extraction_status, error_code FROM documents")
    assert doc == {"status": "pending", "extraction_status": "completed", "error_code": "RuntimeError"}

    good = FlakyEmbedder(ok_calls=10**6)
    assert drain(settings, good).succeeded == 1
    assert good.texts == total - 4  # only the missing chunks were embedded
    assert one(conn, "SELECT count(*) AS n FROM embeddings")["n"] == total
    job = one(conn, "SELECT status, attempts FROM ingestion_jobs")
    assert job == {"status": "succeeded", "attempts": 2}


def test_reprocess_is_idempotent_with_stable_chunk_keys(conn, db_settings, multipage_pdf):
    register(conn, db_settings, multipage_pdf)
    drain(db_settings)
    keys_before = [r["chunk_key"] for r in conn.execute("SELECT chunk_key FROM chunks ORDER BY chunk_index")]
    from docintel.cli import cmd_reprocess
    import argparse

    cmd_reprocess(db_settings, argparse.Namespace(document_id=[1], sha256=None))
    assert drain(db_settings).succeeded == 1
    keys_after = [r["chunk_key"] for r in conn.execute("SELECT chunk_key FROM chunks ORDER BY chunk_index")]
    assert keys_before == keys_after
    assert one(conn, "SELECT count(*) AS n FROM embeddings")["n"] == len(keys_after)
    assert one(conn, "SELECT count(*) AS n FROM pages")["n"] == 3  # replaced, not duplicated
    assert one(conn, "SELECT count(*) AS n FROM ingestion_jobs WHERE status = 'succeeded'")["n"] == 2


def test_reregistering_same_file_is_a_noop(conn, db_settings, multipage_pdf):
    register(conn, db_settings, multipage_pdf)
    drain(db_settings)
    again = register(conn, db_settings, multipage_pdf)
    assert (again.already_known, again.registered, again.jobs_created) == (1, 0, 0)
    assert jobs.queue_counts(conn)["queued"] == 0


def test_worker_stops_gracefully_when_asked(conn, db_settings, multipage_pdf):
    register(conn, db_settings, multipage_pdf)
    w = Worker(db_settings, worker_id="w", embedder=FakeEmbedder(384))
    w.stop_event.set()
    w.run(exit_when_empty=False)  # returns immediately instead of polling forever
    assert jobs.queue_counts(conn)["queued"] == 1  # untouched, no attempt spent
    assert one(conn, "SELECT attempts FROM ingestion_jobs")["attempts"] == 0


@pytest.mark.model
def test_real_model_end_to_end(conn, db_settings, multipage_pdf, real_embedder):
    register(conn, db_settings, multipage_pdf)
    assert drain(db_settings, real_embedder).succeeded == 1
    row = one(conn, "SELECT bool_and(is_real) AS real, min(model_name) AS m FROM embeddings")
    assert row == {"real": True, "m": "BAAI/bge-small-en-v1.5"}
    # The stored vectors are usable: nearest chunk to the question is on page 2.
    from docintel.db import vector_literal

    q = real_embedder.embed_query("What is the penalty for late delivery?")
    best = one(conn, """SELECT c.page_number FROM embeddings e JOIN chunks c ON c.id = e.chunk_id
                        ORDER BY e.embedding <=> %s::vector LIMIT 1""", vector_literal(q))
    assert best["page_number"] == 2
    stored = conn.execute("SELECT embedding::text AS v FROM embeddings LIMIT 1").fetchone()["v"]
    assert np.isclose(np.linalg.norm(np.array([float(x) for x in stored[1:-1].split(",")])), 1.0, atol=1e-3)
