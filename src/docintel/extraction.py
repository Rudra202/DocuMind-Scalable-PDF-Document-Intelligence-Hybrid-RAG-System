"""PDF validation and per-page text extraction using pypdfium2 (BSD/Apache, see W-1)."""

import re
from dataclasses import dataclass, field
from pathlib import Path

import pypdfium2 as pdfium


class PDFValidationError(Exception):
    """The file is not a usable PDF (missing, empty, too big, corrupt, encrypted, no pages)."""


@dataclass(frozen=True)
class PageText:
    page_number: int  # 1-based, as people cite pages
    text: str
    needs_ocr: bool  # too little text: probably a scanned image page

    @property
    def char_count(self) -> int:
        return len(self.text)


@dataclass(frozen=True)
class ExtractedDocument:
    page_count: int
    metadata: dict[str, str]
    pages: list[PageText] = field(default_factory=list)

    @property
    def ocr_page_numbers(self) -> list[int]:
        return [p.page_number for p in self.pages if p.needs_ocr]


def validate_pdf(path: str | Path, max_bytes: int | None = None) -> None:
    """Cheap checks before handing the file to the PDF engine."""
    path = Path(path)
    if not path.is_file():
        raise PDFValidationError(f"file not found: {path}")
    size = path.stat().st_size
    if size == 0:
        raise PDFValidationError("file is empty")
    if max_bytes is not None and size > max_bytes:
        raise PDFValidationError(f"file is {size} bytes, limit is {max_bytes}")
    with open(path, "rb") as f:
        head = f.read(1024)
    if b"%PDF-" not in head:
        raise PDFValidationError("missing %PDF- header: not a PDF file")


_SPACES = re.compile(r"[ \t\f\v]+")
_BLANK_LINES = re.compile(r"\n{3,}")


def normalize_text(text: str) -> str:
    """Make extracted text consistent and safe to store.

    NUL characters are removed because PostgreSQL text columns reject them.
    """
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = _SPACES.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    text = _BLANK_LINES.sub("\n\n", text)
    return text.strip()


def extract_pdf(
    path: str | Path, ocr_min_chars: int = 20, max_bytes: int | None = None
) -> ExtractedDocument:
    """Extract text page by page. Pages with too little text are flagged for OCR."""
    validate_pdf(path, max_bytes)
    try:
        pdf = pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError as e:  # corrupt, password-protected, unsupported
        raise PDFValidationError(f"cannot open PDF: {e}") from e

    try:
        page_count = len(pdf)
        if page_count == 0:
            raise PDFValidationError("PDF has no pages")
        metadata = {k: normalize_text(v) for k, v in pdf.get_metadata_dict(skip_empty=True).items()}
        pages: list[PageText] = []
        for index in range(page_count):
            page = pdf[index]
            try:
                textpage = page.get_textpage()
                try:
                    text = normalize_text(textpage.get_text_range())
                finally:
                    textpage.close()
            finally:
                page.close()
            pages.append(
                PageText(page_number=index + 1, text=text, needs_ocr=len(text) < ocr_min_chars)
            )
    except pdfium.PdfiumError as e:
        raise PDFValidationError(f"failed while reading PDF: {e}") from e
    finally:
        pdf.close()

    return ExtractedDocument(page_count=page_count, metadata=metadata, pages=pages)
