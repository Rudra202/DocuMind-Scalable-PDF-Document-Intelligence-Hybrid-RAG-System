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
