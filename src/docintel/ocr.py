"""OCR fallback (B4) for pages without a usable text layer, using local Tesseract.

pypdfium2 text extraction stays the primary path; only pages flagged `needs_ocr` (fewer than
`ocr_min_chars` extracted characters) are rendered and OCR'd. Nothing leaves the machine.

Engine: the Tesseract command line, fed a PNG on stdin and read from stdout. The command is
configurable (DOCINTEL_OCR_COMMAND); by default a native `tesseract` on PATH is used, otherwise
Ubuntu's Tesseract inside WSL (`wsl.exe -d Ubuntu-24.04 -u root -- tesseract`), installed with
`apt-get install tesseract-ocr` (Apache-2.0). OCR failures never fail a document: the page is
marked and the document still completes with its other pages.
"""

import io
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import pypdfium2 as pdfium

from docintel.extraction import normalize_text

WSL_TESSERACT = ["wsl.exe", "-d", "Ubuntu-24.04", "-u", "root", "--", "tesseract"]
MAX_RENDER_PIXELS = 40_000_000  # ~ A3 at 300 dpi; larger pages are rendered at lower dpi


class OcrUnavailable(RuntimeError):
    """The OCR engine cannot be started (not installed / not configured)."""


class OcrError(RuntimeError):
    """The engine ran but failed on this page."""


class OcrEngine(Protocol):
    name: str

    def image_to_text(self, png: bytes, dpi: int) -> str: ...


class TesseractEngine:
    def __init__(self, command: list[str], lang: str = "eng", timeout_s: float = 120.0) -> None:
        if not command:
            raise OcrUnavailable("empty OCR command")
        self.command, self.lang, self.timeout_s = list(command), lang, timeout_s
        self._version: str | None = None

    @property
    def name(self) -> str:
        return f"tesseract {self.version()}"

    def version(self) -> str:
        if self._version is None:
            out = self._run([*self.command, "--version"], b"")
            first = out.decode("utf-8", errors="replace").splitlines()
            self._version = first[0].replace("tesseract", "").strip() if first else "unknown"
        return self._version

    def _run(self, args: list[str], data: bytes) -> bytes:
        try:
            r = subprocess.run(args, input=data, capture_output=True, timeout=self.timeout_s, check=False)
        except FileNotFoundError as e:
            raise OcrUnavailable(f"OCR command not found: {args[0]}") from e
        except subprocess.TimeoutExpired as e:
            raise OcrError(f"OCR timed out after {self.timeout_s:.0f}s") from e
        if r.returncode != 0:
            msg = r.stderr.decode("utf-8", errors="replace").strip()[-300:]
            if r.returncode in (127, 126) or "not found" in msg.lower() and not r.stdout:
                raise OcrUnavailable(f"OCR engine not available ({r.returncode}): {msg}")
            raise OcrError(f"tesseract exit {r.returncode}: {msg}")
        return r.stdout

    def image_to_text(self, png: bytes, dpi: int) -> str:
        out = self._run([*self.command, "stdin", "stdout", "-l", self.lang, "--dpi", str(dpi), "--psm", "3"], png)
        return out.decode("utf-8", errors="replace")


def resolve_command(configured: str) -> list[str] | None:
    """Explicit DOCINTEL_OCR_COMMAND wins; else native tesseract; else WSL Ubuntu's tesseract."""
    if configured.strip():
        return shlex.split(configured, posix=False)
    native = shutil.which("tesseract")
    if native:
        return [native]
    if shutil.which("wsl.exe"):
        return list(WSL_TESSERACT)
    return None


def create_ocr_engine(settings) -> "TesseractEngine | None":
    if not settings.ocr_enabled:
        return None
    command = resolve_command(settings.ocr_command)
    if command is None:
        return None
    return TesseractEngine(command, lang=settings.ocr_lang, timeout_s=settings.ocr_timeout_s)


@dataclass(frozen=True)
class OcrPageResult:
    page_number: int
    text: str  # normalised; "" on error
    seconds: float
    dpi: int
    error: str | None = None


def render_png(page, dpi: int) -> tuple[bytes, int]:
    """Render a page to grayscale PNG, lowering dpi for very large pages."""
    w_pt, h_pt = page.get_size()
    scale = dpi / 72
    if w_pt * h_pt * scale * scale > MAX_RENDER_PIXELS:
        scale = (MAX_RENDER_PIXELS / (w_pt * h_pt)) ** 0.5
        dpi = max(72, int(scale * 72))
    bitmap = page.render(scale=scale, grayscale=True)
    try:
        img = bitmap.to_pil()
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue(), dpi
    finally:
        bitmap.close()


def ocr_pages(pdf_path: str | Path, page_numbers: list[int], engine: OcrEngine, dpi: int = 300) -> list[OcrPageResult]:
    """OCR the given 1-based pages, one at a time (bounded memory).

    Raises OcrUnavailable if the engine cannot run at all; per-page failures are returned as
    results with `error` set.
    """
    results: list[OcrPageResult] = []
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        for n in page_numbers:
            t0 = time.perf_counter()
            page = pdf[n - 1]
            try:
                png, used_dpi = render_png(page, dpi)
            finally:
                page.close()
            try:
                text = normalize_text(engine.image_to_text(png, used_dpi))
                results.append(OcrPageResult(n, text, round(time.perf_counter() - t0, 3), used_dpi))
            except OcrError as e:
                results.append(OcrPageResult(n, "", round(time.perf_counter() - t0, 3), used_dpi, str(e)))
    finally:
        pdf.close()
    return results
