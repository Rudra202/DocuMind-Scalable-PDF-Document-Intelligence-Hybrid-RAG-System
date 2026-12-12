"""Profile a folder of real PDFs before ingestion (B7): pages, text-layer coverage, SHA-256.

    python benchmarks/realworld_profile.py data/realworld/pdfs > data/realworld/profile.json

Read-only. "low_text_pages" = pages with fewer than 20 extracted characters (the pipeline's
OCR threshold, DOCINTEL_OCR_MIN_CHARS), i.e. the pages the pipeline should send to OCR.
"""

import hashlib
import json
import sys
from pathlib import Path

import pypdfium2 as pdfium


def profile(path: Path, root: Path) -> dict:
    data = path.read_bytes()
    out = {"file": path.relative_to(root).as_posix(), "bytes": len(data),
           "sha256": hashlib.sha256(data).hexdigest()}
    try:
        pdf = pdfium.PdfDocument(data)
    except Exception as e:  # noqa: BLE001
        return {**out, "error": f"{type(e).__name__}: {e}"}
    chars = []
    for i in range(len(pdf)):
        page = pdf[i]
        tp = page.get_textpage()
        chars.append(len(tp.get_text_range().strip()))
        tp.close()
        page.close()
    pdf.close()
    low = [i + 1 for i, c in enumerate(chars) if c < 20]
    return {**out, "pages": len(chars), "chars": sum(chars),
            "low_text_pages": len(low), "low_text_first": low[:10],
            "chars_per_page_median": sorted(chars)[len(chars) // 2] if chars else 0}


def main(folder: str) -> int:
    root = Path(folder)
    rows = [profile(p, root) for p in sorted(root.rglob("*.pdf"))]
    print(json.dumps(rows, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
