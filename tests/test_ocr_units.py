"""B4 OCR tests that need no database.

Offline unit tests use a fake engine; tests marked `ocr` use the real local Tesseract.
"""

import sys

import pytest

from docintel.config import Settings
from docintel.extraction import PageText, extract_pdf
from docintel.ocr import (
    WSL_TESSERACT,
    OcrError,
    OcrPageResult,
    OcrUnavailable,
    TesseractEngine,
    create_ocr_engine,
    ocr_pages,
    render_png,
    resolve_command,
)
from docintel.processing import merge_ocr


class FakeEngine:
    name = "fake-ocr"

    def __init__(self, text="RECOGNISED TEXT FROM THE SCAN", fail_pages=()):
        self.text, self.fail_pages, self.calls = text, set(fail_pages), []

    def image_to_text(self, png, dpi):
        self.calls.append((len(png), dpi))
        if len(self.calls) in self.fail_pages:
            raise OcrError("engine crashed on this page")
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        return f"  {self.text}  \n\n\n page {len(self.calls)} "


# ---------------------------------------------------------------- detection (no OCR for text PDFs)

def test_scanned_pdf_has_no_text_layer(scanned_pdf):
    doc = extract_pdf(scanned_pdf)
    assert doc.page_count == 2 and doc.ocr_page_numbers == [1, 2]
    assert all(p.text == "" for p in doc.pages)


def test_text_pdf_needs_no_ocr(multipage_pdf):
    assert extract_pdf(multipage_pdf).ocr_page_numbers == []


def test_mixed_pdf_only_scanned_page_flagged(mixed_pdf):
    doc = extract_pdf(mixed_pdf)
    assert doc.ocr_page_numbers == [2] and "maintenance" in doc.pages[0].text


# ---------------------------------------------------------------- merge logic

def _pages(*specs):
    return [PageText(i + 1, t, needs_ocr=n) for i, (t, n) in enumerate(specs)]


def test_merge_no_ocr_needed():
    plans, status = merge_ocr(_pages(("normal text page", False)), None, None)
    assert status == "not_needed" and [p.status for p in plans] == ["extracted"]


def test_merge_success_uses_ocr_text():
    plans, status = merge_ocr(_pages(("long enough text", False), ("", True)),
                              [OcrPageResult(2, "ocr words here", 0.5, 300)], None)
    assert status == "completed"
    assert [p.status for p in plans] == ["extracted", "ocr_completed"]
    assert plans[1].page.text == "ocr words here" and plans[1].metadata["ocr"]["chars"] == 14


def test_merge_keeps_longer_extracted_text():
    plans, _ = merge_ocr(_pages(("p. 3 footer", True)), [OcrPageResult(1, "3", 0.1, 300)], None)
    assert plans[0].page.text == "p. 3 footer" and plans[0].status == "ocr_completed"


def test_merge_failure_and_not_run():
    plans, status = merge_ocr(_pages(("", True), ("", True)),
                              [OcrPageResult(1, "", 0.2, 300, error="tesseract exit 1")], "over cap")
    assert [p.status for p in plans] == ["failed", "ocr_required"]
    assert status == "failed" and plans[1].metadata["ocr"]["skipped"] == "over cap"
    _, status2 = merge_ocr(_pages(("", True)), None, "OCR unavailable: x")
    assert status2 == "required"


# ---------------------------------------------------------------- rendering / engine plumbing

def test_ocr_pages_renders_only_requested_pages(mixed_pdf):
    eng = FakeEngine()
    res = ocr_pages(mixed_pdf, [2], eng, dpi=150)
    assert len(eng.calls) == 1 and eng.calls[0][1] == 150
    assert res[0].page_number == 2 and res[0].text.startswith("RECOGNISED TEXT") and res[0].error is None


def test_ocr_pages_isolates_page_failures(scanned_pdf):
    res = ocr_pages(scanned_pdf, [1, 2], FakeEngine(fail_pages={1}), dpi=100)
    assert res[0].error and res[0].text == "" and res[1].error is None


def test_render_caps_huge_pages(tmp_path):
    from reportlab.pdfgen import canvas

    p = tmp_path / "poster.pdf"
    c = canvas.Canvas(str(p), pagesize=(5000, 5000))  # 1.76 m square
    c.drawString(100, 100, "x")
    c.showPage()
    c.save()
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(p))
    png, dpi = render_png(pdf[0], 300)
    pdf.close()
    assert dpi < 300 and len(png) > 0


def test_resolve_command(monkeypatch):
    assert resolve_command('"C:/x/tesseract.exe"')[0].strip('"') == "C:/x/tesseract.exe"
    monkeypatch.setattr("shutil.which", lambda n: "C:/bin/tesseract.exe" if n == "tesseract" else None)
    assert resolve_command("") == ["C:/bin/tesseract.exe"]
    monkeypatch.setattr("shutil.which", lambda n: "C:/Windows/System32/wsl.exe" if n == "wsl.exe" else None)
    assert resolve_command("") == WSL_TESSERACT
    monkeypatch.setattr("shutil.which", lambda n: None)
    assert resolve_command("") is None


def test_ocr_disabled_gives_no_engine():
    assert create_ocr_engine(Settings(_env_file=None, ocr_enabled=False)) is None


@pytest.mark.parametrize("kw", [{"ocr_dpi": 50}, {"ocr_dpi": 1200}, {"ocr_timeout_s": 0}, {"ocr_max_pages": -1}])
def test_ocr_settings_validated(kw):
    with pytest.raises(ValueError):
        Settings(_env_file=None, **kw)


def test_engine_error_mapping(tmp_path):
    with pytest.raises(OcrUnavailable):
        TesseractEngine([str(tmp_path / "no-such-tesseract.exe")]).image_to_text(b"x", 300)
    with pytest.raises(OcrError, match="exit 3"):
        TesseractEngine([sys.executable, "-c", "import sys; sys.exit(3)"]).image_to_text(b"x", 300)
    with pytest.raises(OcrError, match="timed out"):
        TesseractEngine([sys.executable, "-c", "import time; time.sleep(10)"], timeout_s=0.5).image_to_text(b"x", 300)
    with pytest.raises(OcrUnavailable):
        TesseractEngine([])


# ---------------------------------------------------------------- real Tesseract

@pytest.mark.ocr
def test_real_tesseract_reads_scanned_pdf(scanned_pdf, tesseract):
    res = ocr_pages(scanned_pdf, [1, 2], tesseract, dpi=300)
    assert all(r.error is None for r in res)
    page1, page2 = res[0].text.lower(), res[1].text.lower()
    for word in ("inv-2026-0417", "kestrel logistics", "8,431.50", "30 days"):
        assert word in page1, (word, res[0].text)
    assert "harbour road" in page2
    assert tesseract.name.startswith("tesseract 5")


@pytest.mark.ocr
def test_real_tesseract_on_mixed_pdf(mixed_pdf, tesseract):
    [r] = ocr_pages(mixed_pdf, extract_pdf(mixed_pdf).ocr_page_numbers, tesseract)
    assert r.page_number == 2 and "wc-7781" in r.text.lower()
