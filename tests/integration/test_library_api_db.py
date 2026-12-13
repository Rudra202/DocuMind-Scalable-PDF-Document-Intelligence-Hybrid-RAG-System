"""Integration (B11): the web-app API against docintel_test.

upload -> existing registration -> job queue -> existing Worker -> library / status / stats ->
hybrid search -> original PDF (inline, download, Range). Uses the FakeEmbedder (fast).
"""

import pytest
from fastapi.testclient import TestClient

from docintel.api import create_app
from docintel.embeddings import FakeEmbedder
from docintel.worker import Worker

pytestmark = pytest.mark.integration


@pytest.fixture
def mk(tmp_path, pdf_maker):
    def make(name, pages):
        return pdf_maker(tmp_path / name, pages).read_bytes()
    return make


@pytest.fixture
def api(conn, db_settings):
    with TestClient(create_app(db_settings, embedder=FakeEmbedder(384))) as c:
        yield c


def _upload(c, body, filename):
    return c.post("/documents/upload", params={"filename": filename}, content=body,
                  headers={"Content-Type": "application/pdf"})


def _work(settings):
    return Worker(settings, worker_id="b11-test", embedder=FakeEmbedder(384)).run(exit_when_empty=True)


def test_upload_queue_process_search_and_open(api, conn, db_settings, mk):
    body = mk("src.pdf", [
        ["Introduction to the harbour survey."],
        ["The quarterly turbine inspection found corrosion on blade seven.",
         "Maintenance crews replaced the pitch bearing."],
    ])
    r = _upload(api, body, "Harbour Survey 2026.pdf")
    assert r.status_code == 201, r.text
    up = r.json()
    assert up["duplicate"] is False and up["status"] == "queued"
    assert up["filename"] == "Harbour Survey 2026.pdf"
    doc_id, job_id = up["document_id"], up["job_id"]
    assert job_id is not None and up["document"]["stage"] == "queued"
    assert up["document"]["job"]["status"] == "queued"
    for key in ("storage_path", "source_path"):
        assert key not in up["document"]
    assert "C:\\" not in r.text and str(db_settings.data_dir) not in r.text

    # Exactly one document, one source, one queued job: the existing pipeline did the work.
    row = conn.execute("""SELECT (SELECT count(*) FROM documents) d, (SELECT count(*) FROM document_sources) s,
                                 (SELECT count(*) FROM ingestion_jobs WHERE status = 'queued') j""").fetchone()
    assert (row["d"], row["s"], row["j"]) == (1, 1, 1)
    # Original copied into the store; the temporary upload copy was removed.
    stored = conn.execute("SELECT storage_path FROM documents WHERE id = %s", (doc_id,)).fetchone()["storage_path"]
    assert stored.startswith(str(db_settings.originals_dir))
    uploads = db_settings.uploads_dir
    assert [p.name for p in uploads.iterdir()] == [".incoming"] and not any((uploads / ".incoming").iterdir())

    # Status before processing, via detail and batch endpoints.
    assert api.get(f"/documents/{doc_id}").json()["status"] == "pending"
    assert api.get("/documents/batch", params={"ids": str(doc_id)}).json()["items"][0]["stage"] == "queued"

    ws = _work(db_settings)
    assert ws.succeeded == 1 and ws.failed == 0

    d = api.get(f"/documents/{doc_id}").json()
    assert d["status"] == "completed" and d["stage"] == "completed" and d["searchable"] is True
    assert d["page_count"] == 2 and d["chunk_count"] >= 1 and d["embedded_chunks"] == d["chunk_count"]
    assert d["job"]["status"] == "succeeded" and d["job"]["id"] == job_id

    lib = api.get("/documents", params={"q": "harbour"}).json()
    assert lib["total"] == 1 and lib["items"][0]["id"] == doc_id
    assert api.get("/documents", params={"status": "failed"}).json()["total"] == 0

    stats = api.get("/stats").json()
    assert stats["total_documents"] == 1 and stats["completed"] == 1 and stats["failed"] == 0
    assert stats["total_pages"] == 2 and stats["total_chunks"] == d["chunk_count"]

    s = api.post("/search", json={"query": "turbine inspection corrosion", "mode": "hybrid", "top_k": 3}).json()
    top = s["results"][0]
    assert top["document_id"] == doc_id and top["filename"] == "Harbour Survey 2026.pdf"
    assert top["page_number"] == 2

    f = api.get(f"/documents/{doc_id}/file")
    assert f.status_code == 200 and f.content == body
    assert f.headers["content-type"] == "application/pdf"
    assert f.headers["content-disposition"].startswith("inline")
    assert f.headers["x-content-type-options"] == "nosniff"
    dl = api.get(f"/documents/{doc_id}/file", params={"download": "true"})
    assert dl.status_code == 200 and dl.headers["content-disposition"].startswith("attachment")
    assert "Harbour%20Survey%202026.pdf" in dl.headers["content-disposition"]  # RFC 5987 filename*

    part = api.get(f"/documents/{doc_id}/file", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and part.content == body[:100]
    assert part.headers["content-range"] == f"bytes 0-99/{len(body)}"


def test_duplicate_upload_creates_nothing(api, conn, db_settings, mk):
    body = mk("a.pdf", [["Duplicate detection sample text."]])
    first = _upload(api, body, "original.pdf").json()
    again = _upload(api, body, "renamed copy.pdf")
    assert again.status_code == 200
    dup = again.json()
    assert dup["duplicate"] is True and dup["status"] == "duplicate"
    assert dup["document_id"] == first["document_id"] and dup["document"]["filename"] == "original.pdf"
    row = conn.execute("""SELECT (SELECT count(*) FROM documents) d, (SELECT count(*) FROM document_sources) s,
                                 (SELECT count(*) FROM ingestion_jobs) j""").fetchone()
    assert (row["d"], row["s"], row["j"]) == (1, 1, 1)
    assert not any((db_settings.uploads_dir / ".incoming").iterdir())


def test_malformed_pdf_is_queued_then_failed_gracefully(api, conn, db_settings):
    r = _upload(api, b"%PDF-1.7\nthis is not really a pdf body\n%%EOF", "broken.pdf")
    assert r.status_code == 201
    doc_id = r.json()["document_id"]
    ws = _work(db_settings)
    assert ws.failed == 1
    d = api.get(f"/documents/{doc_id}").json()
    assert d["status"] == "failed" and d["stage"] == "failed" and d["error_code"] == "corrupt"
    assert d["searchable"] is False
    assert api.get("/stats").json()["failed"] == 1
    assert api.get("/documents", params={"status": "failed"}).json()["items"][0]["id"] == doc_id


def test_invalid_and_missing_documents(api, conn, db_settings, mk):
    assert api.get("/documents/999999").status_code == 404
    assert api.get("/documents/999999/file").status_code == 404
    body = mk("m.pdf", [["File that will go missing."]])
    doc_id = _upload(api, body, "missing.pdf").json()["document_id"]
    stored = conn.execute("SELECT storage_path FROM documents WHERE id = %s", (doc_id,)).fetchone()["storage_path"]
    from pathlib import Path
    Path(stored).unlink()
    r = api.get(f"/documents/{doc_id}/file")
    assert r.status_code == 404 and r.json()["detail"] == "original PDF is not available on this machine"
    assert "C:" not in r.text


def test_tampered_store_file_is_not_served(api, conn, db_settings, mk):
    body = mk("t.pdf", [["Integrity checked before serving."]])
    doc_id = _upload(api, body, "tamper.pdf").json()["document_id"]
    stored = conn.execute("SELECT storage_path FROM documents WHERE id = %s", (doc_id,)).fetchone()["storage_path"]
    from pathlib import Path
    data = bytearray(Path(stored).read_bytes())
    data[-10] ^= 0xFF  # same size, different bytes
    Path(stored).write_bytes(bytes(data))
    assert api.get(f"/documents/{doc_id}/file").status_code == 404


def test_path_traversal_filename_stays_inside_uploads(api, conn, db_settings, mk):
    body = mk("p.pdf", [["Traversal attempt."]])
    r = _upload(api, body, "../../../outside.pdf")
    assert r.status_code == 201 and r.json()["filename"] == "outside.pdf"
    assert not (db_settings.data_dir.parent / "outside.pdf").exists()
    src = conn.execute("SELECT source_path FROM document_sources").fetchone()["source_path"]
    assert src.startswith(str(db_settings.uploads_dir)) and src.endswith("outside.pdf")


def test_library_pagination_sort_and_filter_escaping(api, conn, db_settings, mk):
    for i in range(5):
        _upload(api, mk(f"{i}.pdf", [[f"Document number {i} unique {i * 7919}"]]),
                f"doc_{i}.pdf")
    page = api.get("/documents", params={"limit": 2, "offset": 2, "sort": "name"}).json()
    assert page["total"] == 5 and [x["filename"] for x in page["items"]] == ["doc_2.pdf", "doc_3.pdf"]
    # '_' and '%' are literal in the filename filter, not wildcards.
    assert api.get("/documents", params={"q": "c_1"}).json()["total"] == 1
    assert api.get("/documents", params={"q": "%"}).json()["total"] == 0
    assert api.get("/documents", params={"q": "'; DROP TABLE documents; --"}).json()["total"] == 0
    assert conn.execute("SELECT count(*) n FROM documents").fetchone()["n"] == 5
