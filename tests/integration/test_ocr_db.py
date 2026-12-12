"""Integration (B4): OCR fallback through the real pipeline (register -> worker -> DB -> search)."""

import contextlib

import pytest

from docintel import search as S
from docintel.db import connection
from docintel.embeddings import FakeEmbedder
from docintel.ocr import OcrError, OcrUnavailable
from docintel.registration import register_paths
from docintel.worker import Worker

pytestmark = pytest.mark.integration


class SpyEngine:
    """Wraps an engine (or fakes one) and counts calls."""

    name = "spy"

    def __init__(self, inner=None, text="SCANNED PAGE TEXT kestrel invoice", fail=False, unavailable=False):
        self.inner, self.text, self.fail, self.unavailable, self.calls = inner, text, fail, unavailable, 0
        if inner is not None:
            self.name = inner.name

    def image_to_text(self, png, dpi):
        self.calls += 1
        if self.unavailable:
            raise OcrUnavailable("tesseract not installed")
        if self.fail:
            raise OcrError("tesseract exit 1: corrupt image")
        return self.inner.image_to_text(png, dpi) if self.inner else self.text


def ingest(conn, settings, path, engine):
    register_paths(conn, [path], settings, None)
    w = Worker(settings, worker_id="t", embedder=FakeEmbedder(384), ocr_engine=engine)
    stats = w.run(exit_when_empty=True)
    assert stats.failed == 0 and stats.succeeded == 1
    return conn.execute("SELECT * FROM documents").fetchone()


def pages(conn):
    return conn.execute("SELECT page_number, status, needs_ocr, char_count, text, metadata "
                        "FROM pages ORDER BY page_number").fetchall()


def test_text_pdf_never_calls_ocr(conn, db_settings, multipage_pdf):
    spy = SpyEngine()
    doc = ingest(conn, db_settings, multipage_pdf, spy)
    assert spy.calls == 0 and doc["ocr_status"] == "not_needed" and doc["ocr_page_count"] == 0
    assert {p["status"] for p in pages(conn)} == {"extracted"}
    assert "ocr" not in doc["metadata"]


def test_scanned_pdf_is_ocrd_chunked_and_embedded(conn, db_settings, scanned_pdf):
    spy = SpyEngine()
    doc = ingest(conn, db_settings, scanned_pdf, spy)
    assert spy.calls == 2
    assert (doc["status"], doc["ocr_status"], doc["ocr_page_count"]) == ("completed", "completed", 2)
    ps = pages(conn)
    assert [p["status"] for p in ps] == ["ocr_completed", "ocr_completed"]
    assert all(p["needs_ocr"] and "kestrel" in p["text"] and p["metadata"]["ocr"]["chars"] > 0 for p in ps)
    n_chunks = conn.execute("SELECT count(*) AS n FROM chunks").fetchone()["n"]
    n_emb = conn.execute("SELECT count(*) AS n FROM embeddings").fetchone()["n"]
    assert n_chunks == n_emb == doc["chunk_count"] >= 2
    assert doc["metadata"]["ocr"]["status"] == "completed" and doc["metadata"]["ocr"]["pages_needed"] == 2


def test_mixed_pdf_ocrs_only_the_scanned_page(conn, db_settings, mixed_pdf):
    spy = SpyEngine()
    ingest(conn, db_settings, mixed_pdf, spy)
    assert spy.calls == 1
    assert [p["status"] for p in pages(conn)] == ["extracted", "ocr_completed"]


def test_ocr_engine_unavailable_completes_as_required(conn, db_settings, scanned_pdf):
    doc = ingest(conn, db_settings, scanned_pdf, SpyEngine(unavailable=True))
    assert (doc["status"], doc["ocr_status"]) == ("completed", "required")
    assert [p["status"] for p in pages(conn)] == ["ocr_required", "ocr_required"]
    assert "unavailable" in doc["metadata"]["ocr"]["note"]
    assert doc["chunk_count"] == 0  # nothing to search yet; reprocess after installing OCR


def test_ocr_disabled_completes_as_required(conn, db_settings, scanned_pdf):
    doc = ingest(conn, db_settings, scanned_pdf, None)
    assert doc["ocr_status"] == "required" and "disabled" in doc["metadata"]["ocr"]["note"]


def test_ocr_page_errors_are_recorded_not_fatal(conn, db_settings, mixed_pdf):
    doc = ingest(conn, db_settings, mixed_pdf, SpyEngine(fail=True))
    assert (doc["status"], doc["ocr_status"]) == ("completed", "failed")
    p1, p2 = pages(conn)
    assert p1["status"] == "extracted" and p2["status"] == "failed"
    assert "corrupt image" in p2["metadata"]["ocr"]["error"]
    assert doc["chunk_count"] >= 1  # the text page is still searchable


def test_ocr_page_cap(conn, db_settings, scanned_pdf):
    capped = db_settings.model_copy(update={"ocr_max_pages": 1})
    spy = SpyEngine()
    doc = ingest(conn, capped, scanned_pdf, spy)
    assert spy.calls == 1 and doc["ocr_status"] == "required"
    assert [p["status"] for p in pages(conn)] == ["ocr_completed", "ocr_required"]
    assert doc["metadata"]["ocr"]["pages_over_cap"] == 1


def test_reprocess_after_ocr_becomes_available(conn, db_settings, scanned_pdf):
    from docintel.cli import reprocess_documents

    ingest(conn, db_settings, scanned_pdf, SpyEngine(unavailable=True))
    reprocess_documents(conn, [1], [], 3)
    w = Worker(db_settings, worker_id="t", embedder=FakeEmbedder(384), ocr_engine=SpyEngine())
    assert w.run(exit_when_empty=True).succeeded == 1
    doc = conn.execute("SELECT ocr_status, chunk_count FROM documents").fetchone()
    assert doc["ocr_status"] == "completed" and doc["chunk_count"] >= 2


@pytest.mark.ocr
def test_real_tesseract_pipeline_and_search(conn, db_settings, scanned_pdf, tesseract):
    spy = SpyEngine(inner=tesseract)
    doc = ingest(conn, db_settings, scanned_pdf, spy)
    assert spy.calls == 2 and doc["ocr_status"] == "completed"
    assert doc["metadata"]["ocr"]["engine"].startswith("tesseract 5")
    svc = S.SearchService(db_settings, lambda: connection(db_settings), lambda: FakeEmbedder(384))
    resp = svc.search("Kestrel Logistics invoice", mode="fts")
    assert resp.results and resp.results[0].page_number == 1
    assert "inv-2026-0417" in resp.results[0].text.lower()
    resp2 = svc.search("Harbour Road", mode="fts")
    assert resp2.results[0].page_number == 2


def _garbled_layer_pdf(path, clean_lines, garbled_words, scan_image):
    """A page like an archive scan: the image shows clean text, the (invisible) text layer is garbled."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(path), pagesize=A4)
    w, h = A4
    c.drawImage(ImageReader(scan_image(clean_lines)), 0, 0, width=w, height=h)
    t = c.beginText(60, h - 80)
    t.setTextRenderMode(3)  # invisible, like an OCR layer over a scan
    t.setFont("Helvetica", 10)
    for i in range(0, len(garbled_words), 6):
        t.textLine(" ".join(garbled_words[i:i + 6]))
    c.drawText(t)
    c.showPage()
    c.save()
    return path


CLEAN = ["The quarterly turbine inspection report describes", "blade erosion found on the second stage rotor",
         "and recommends replacing the bearings before winter", "operations resume at the northern plant."]
GARBLED = ("Thequarterly turbinelnspection rep0rtdescribes bladeer0sion foundonthe sec0ndstage r0tor "
           "andrecommends replac1ngthe bearingsbefore wlnter operati0ns resumeat thenorthern p1ant").split()


@pytest.mark.ocr
@pytest.mark.parametrize("threshold,replaced", [(0.6, True), (0.0, False)])
def test_garbled_text_layer_is_reocrd_only_when_enabled(conn, db_settings, tmp_path, tesseract, scan_image_maker,
                                                        threshold, replaced):
    pdf = _garbled_layer_pdf(tmp_path / "garbled_scan.pdf", CLEAN, GARBLED, scan_image_maker)
    settings = db_settings.model_copy(update={"ocr_quality_threshold": threshold})
    doc = ingest(conn, settings, pdf, tesseract)
    page = conn.execute("SELECT status, text, metadata FROM pages WHERE document_id = %s", (doc["id"],)).fetchone()
    svc = S.SearchService(settings, lambda: connection(settings), lambda: FakeEmbedder(384))
    found = svc.search("turbine inspection bearings", mode="fts").results
    if replaced:
        assert page["status"] == "ocr_completed" and page["metadata"]["ocr"]["replaced"] is True
        assert page["metadata"]["ocr"]["quality_before"] < 0.6 < page["metadata"]["ocr"]["quality_ocr"]
        assert "bearings" in page["text"].lower() and doc["metadata"]["ocr"]["quality_replaced"] == 1
        assert found and found[0].page_number == 1
    else:
        assert page["status"] == "extracted" and "Thequarterly" in page["text"]
        assert "ocr" not in (doc["metadata"] or {})
