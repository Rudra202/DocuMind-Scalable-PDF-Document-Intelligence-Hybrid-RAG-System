"""Shared fixtures: tiny PDFs generated on the fly (no real/confidential files needed)."""

from pathlib import Path

import pytest
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def make_pdf(path: Path, pages: list[list[str]], title: str = "", author: str = "") -> Path:
    """Write a PDF where pages[i] is the list of text lines on page i+1 (empty list = blank page)."""
    c = canvas.Canvas(str(path), pagesize=A4)
    if title:
        c.setTitle(title)
    if author:
        c.setAuthor(author)
    for lines in pages:
        y = 800
        for line in lines:
            c.drawString(50, y, line)
            y -= 16
        c.showPage()
    c.save()
    return path


def _font(size: int):
    from PIL import ImageFont

    for f in (r"C:\Windows\Fonts\arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if Path(f).is_file():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default(size=size)


def scan_image(lines: list[str], size=(1700, 2200)):
    """A white 'scanned page' image (200 dpi A4-ish) with black text lines."""
    from PIL import Image, ImageDraw

    img = Image.new("L", size, 255)
    d = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        d.text((150, 200 + i * 70), line, font=_font(36), fill=0)
    return img


def make_scanned_pdf(path: Path, pages: list[list[str]]) -> Path:
    """Image-only PDF (no text layer): what a scanner produces. pypdfium2 extracts nothing."""
    imgs = [scan_image(lines) for lines in pages]
    imgs[0].save(path, "PDF", resolution=200, save_all=True, append_images=imgs[1:])
    return path


def make_mixed_pdf(path: Path, text_lines: list[str], scanned_lines: list[str]) -> Path:
    """Page 1: real text layer. Page 2: scanned image only."""
    from reportlab.lib.utils import ImageReader

    c = canvas.Canvas(str(path), pagesize=A4)
    y = 800
    for line in text_lines:
        c.drawString(50, y, line)
        y -= 16
    c.showPage()
    w, h = A4
    c.drawImage(ImageReader(scan_image(scanned_lines)), 0, 0, width=w, height=h)
    c.showPage()
    c.save()
    return path


@pytest.fixture
def scanned_pdf(tmp_path: Path) -> Path:
    return make_scanned_pdf(tmp_path / "scanned_invoice.pdf", [
        ["Scanned invoice INV-2026-0417", "Customer: Kestrel Logistics Ltd",
         "Total amount due: 8,431.50 EUR", "Payment within 30 days of delivery."],
        ["Page two of the scanned invoice.", "Delivery address: 14 Harbour Road, Leith."],
    ])


@pytest.fixture
def mixed_pdf(tmp_path: Path) -> Path:
    return make_mixed_pdf(
        tmp_path / "mixed.pdf",
        ["This first page has a normal text layer about maintenance schedules."],
        ["Second page was scanned: warranty claim WC-7781 approved."],
    )


@pytest.fixture(scope="session")
def tesseract():
    """Real local Tesseract (native or WSL Ubuntu). Tests needing it are BLOCKED if absent."""
    from docintel.ocr import OcrUnavailable, TesseractEngine, resolve_command

    cmd = resolve_command("")
    if cmd is None:
        pytest.skip("BLOCKED: no Tesseract command (native or WSL) available")
    engine = TesseractEngine(cmd)
    try:
        engine.version()
    except OcrUnavailable as e:
        pytest.skip(f"BLOCKED: Tesseract unavailable: {e}")
    return engine


@pytest.fixture
def scan_image_maker():
    """scan_image as a fixture (a rendered 'scanned page' image with the given text lines)."""
    return scan_image


@pytest.fixture
def pdf_maker():
    """make_pdf as a fixture, so tests in sub-folders need not import this conftest."""
    return make_pdf


@pytest.fixture
def multipage_pdf(tmp_path: Path) -> Path:
    return make_pdf(
        tmp_path / "contract.pdf",
        [
            ["Supply Agreement between Acme Ltd and Supplier X.", "Effective date: 1 March 2024."],
            ["Clause 12.3 Late delivery penalty.", "The supplier pays 0.5% of order value per day,",
             "capped at 10% of the total order value."],
            ["Clause 20 Governing law.", "This agreement is governed by the laws of England."],
        ],
        title="Supply Agreement",
        author="Legal Team",
    )


@pytest.fixture
def pdf_with_blank_page(tmp_path: Path) -> Path:
    return make_pdf(
        tmp_path / "scanned_like.pdf",
        [["This first page has plenty of normal selectable text."], [], ["Third page text is here too."]],
    )


@pytest.fixture
def corrupt_pdf(tmp_path: Path) -> Path:
    p = tmp_path / "corrupt.pdf"
    p.write_bytes(b"%PDF-1.7\n this is not really a pdf body \n%%EOF")
    return p


@pytest.fixture
def not_a_pdf(tmp_path: Path) -> Path:
    p = tmp_path / "notes.pdf"
    p.write_text("just a text file renamed to .pdf", encoding="utf-8")
    return p


@pytest.fixture
def empty_file(tmp_path: Path) -> Path:
    p = tmp_path / "empty.pdf"
    p.write_bytes(b"")
    return p


@pytest.fixture(scope="session")
def real_embedder():
    """The real local model, loaded once per test run - from models/ only, never downloaded
    (no network during tests). On a fresh checkout fetch it once with DOCINTEL_LOCAL_ONLY=false."""
    from docintel.embeddings import FastEmbedEmbedder

    return FastEmbedEmbedder(
        cache_dir=PROJECT_ROOT / "models",
        query_prefix="Represent this sentence for searching relevant passages: ",
        local_files_only=True,
    )
