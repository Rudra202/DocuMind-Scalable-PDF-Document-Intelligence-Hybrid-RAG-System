"""Offline tests for the B11 web-app API layer: upload validation, filename safety, message
scrubbing, stage derivation, CORS and settings. No database (search service is stubbed)."""

import pytest
from fastapi.testclient import TestClient

from docintel import library
from docintel.api import create_app
from docintel.config import Settings


class _Stub:
    def search(self, *a, **k):  # pragma: no cover - not used here
        raise AssertionError


@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, db_password="x", data_dir=tmp_path / "data", upload_max_size_mb=1)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings, service=_Stub())) as c:
        yield c


def _upload(c, body: bytes, filename="paper.pdf", ctype="application/pdf"):
    headers = {"Content-Type": ctype} if ctype else {}
    return c.post("/documents/upload", params={"filename": filename}, content=body, headers=headers)


def _no_leftovers(settings):
    incoming = settings.uploads_dir / ".incoming"
    return not incoming.exists() or not any(incoming.iterdir())


# ------------------------------------------------------------ upload rejections (before the DB)

def test_rejects_non_pdf_extension(client, settings):
    r = _upload(client, b"%PDF-1.7\n...", filename="notes.txt")
    assert r.status_code == 415 and r.json()["code"] == "not_pdf_extension"
    assert _no_leftovers(settings)


def test_rejects_wrong_content_type(client, settings):
    r = _upload(client, b"%PDF-1.7\n...", ctype="text/plain")
    assert r.status_code == 415 and r.json()["code"] == "unsupported_media_type"
    r = _upload(client, b"%PDF-1.7\n...", ctype=None)
    assert r.status_code == 415


def test_rejects_empty_file(client, settings):
    r = _upload(client, b"")
    assert r.status_code == 400 and r.json()["code"] == "empty"
    assert _no_leftovers(settings)


def test_rejects_content_without_pdf_signature(client, settings):
    r = _upload(client, b"MZ\x90\x00 this is an executable pretending to be a pdf" * 10)
    assert r.status_code == 415 and r.json()["code"] == "not_pdf"
    assert _no_leftovers(settings)


def test_rejects_oversized_by_content_length(client, settings):
    r = _upload(client, b"%PDF-1.7\n" + b"0" * (1024 * 1024 + 10))
    assert r.status_code == 413 and r.json()["code"] == "too_large"
    assert _no_leftovers(settings)


def test_rejects_oversized_stream_without_content_length(client, settings):
    def gen():  # chunked transfer: no Content-Length, limit enforced while streaming
        yield b"%PDF-1.7\n"
        for _ in range(20):
            yield b"0" * 65536

    r = client.post("/documents/upload", params={"filename": "big.pdf"}, content=gen(),
                    headers={"Content-Type": "application/pdf"})
    assert r.status_code == 413 and r.json()["code"] == "too_large"
    assert _no_leftovers(settings)


def test_valid_pdf_without_database_is_503_and_cleaned_up(client, settings):
    r = _upload(client, b"%PDF-1.7\n%minimal\n")
    assert r.status_code == 503
    assert _no_leftovers(settings)


def test_missing_filename_is_422(client):
    r = client.post("/documents/upload", content=b"%PDF-1.7", headers={"Content-Type": "application/pdf"})
    assert r.status_code == 422


# ------------------------------------------------------------ filenames and paths

@pytest.mark.parametrize("raw, expected", [
    ("report.pdf", "report.pdf"),
    ("Report FINAL.PDF", "Report FINAL.pdf"),
    ("../../etc/passwd.pdf", "passwd.pdf"),
    ("..\\..\\Windows\\system32\\evil.pdf", "evil.pdf"),
    ("C:\\Users\\me\\secret plan.pdf", "secret plan.pdf"),
    ("/abs/path/x.pdf", "x.pdf"),
    ("a\x00b\x1fc.pdf", "abc.pdf"),
    ("weird<>:\"|?*name.pdf", "weird name.pdf"),
    ("résumé – 2026.pdf", "résumé 2026.pdf"),
])
def test_safe_filename(raw, expected):
    assert library.safe_filename(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", "noext", "archive.pdf.exe", "x.pdf/", "../", "..pdf", "....pdf"])
def test_safe_filename_rejects(raw):
    with pytest.raises(library.UploadRejected):
        library.safe_filename(raw)


def test_safe_filename_length_capped():
    out = library.safe_filename("a" * 500 + ".pdf")
    assert out.endswith(".pdf") and len(out) <= 154


def test_scrub_message_removes_paths():
    msg = library.scrub_message(r"file not found: C:\Users\me\data\x.pdf and /home/me/data/y.pdf here")
    assert "Users" not in msg and "/home" not in msg and msg.count("<path>") == 2
    assert library.scrub_message("corrupt: PDFium error 3") == "corrupt: PDFium error 3"
    assert library.scrub_message(None) is None


# ------------------------------------------------------------ stage derivation

@pytest.mark.parametrize("row, stage", [
    ({"status": "completed"}, "completed"),
    ({"status": "failed"}, "failed"),
    ({"status": "pending", "job_status": "queued", "job_attempts": 0}, "queued"),
    ({"status": "pending", "job_status": "queued", "job_attempts": 1}, "retry_scheduled"),
    ({"status": "pending", "job_status": None}, "queued"),
    ({"status": "processing", "extraction_status": "pending", "job_status": "running"}, "extracting"),
    ({"status": "processing", "extraction_status": "completed", "job_status": "running"}, "embedding"),
    ({"status": "pending", "extraction_status": "pending", "job_status": "running"}, "extracting"),
])
def test_processing_stage(row, stage):
    assert library.processing_stage(row) == stage


# ------------------------------------------------------------ routes, CORS, settings

def test_invalid_document_ids_are_422(client):
    assert client.get("/documents/abc").status_code == 422
    assert client.get("/documents/0").status_code == 422
    assert client.get("/documents/-5/file").status_code == 422
    assert client.get("/documents/batch", params={"ids": "1,x"}).status_code == 422
    assert client.get("/documents", params={"status": "bogus"}).status_code == 422
    assert client.get("/documents", params={"limit": 1000}).status_code == 422


def test_routes_without_database_are_503(client):
    assert client.get("/documents").status_code == 503
    assert client.get("/stats").status_code == 503
    assert client.get("/documents/1/file").status_code == 503


def test_cors_allows_only_configured_origin(client):
    ok = client.options("/documents", headers={"Origin": "http://localhost:3000",
                                               "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:3000"
    bad = client.options("/documents", headers={"Origin": "http://evil.example",
                                                "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in bad.headers


def test_upload_limit_cannot_exceed_pipeline_limit():
    with pytest.raises(ValueError):
        Settings(_env_file=None, max_file_size_mb=50, upload_max_size_mb=100)


def test_cors_origin_format_checked():
    with pytest.raises(ValueError):
        Settings(_env_file=None, api_cors_origins="localhost:3000")
    assert Settings(_env_file=None, api_cors_origins="http://a:1, http://b:2").cors_origins == ["http://a:1", "http://b:2"]
