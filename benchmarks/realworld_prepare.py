"""Build the B7 ingest folder from the downloaded originals (which are never modified).

    python benchmarks/realworld_prepare.py --raw data/realworld/raw --out data/realworld/pdfs

* copies every original PDF (byte-identical, same category folders);
* duplicates/: a byte-identical copy of one paper under another name (duplicate detection);
* scanned_imageonly/: pages of two real NACA scans rendered at 300 dpi and saved as image-only
  PDFs (no text layer), so the OCR fallback runs on real scan imagery. Labelled as derived.
"""

import argparse
import shutil
from pathlib import Path

import pypdfium2 as pdfium

DERIVED = [  # (source, pages 1-based inclusive, output name)
    ("scanned/naca_tr1135_compressible_flow.pdf", (1, 12), "naca_tr1135_p1-12_imageonly.pdf"),
    ("scanned/naca_compressible_flow_tables_air.pdf", (1, 6), "naca_flow_tables_air_p1-6_imageonly.pdf"),
]
DUPLICATE = ("research/arxiv_1706.03762_attention.pdf", "attention_is_all_you_need_COPY.pdf")


def image_only(src: Path, first: int, last: int, out: Path, dpi: int = 300) -> None:
    pdf = pdfium.PdfDocument(str(src))
    images = []
    for i in range(first - 1, last):
        page = pdf[i]
        images.append(page.render(scale=dpi / 72, grayscale=True).to_pil().convert("L"))
        page.close()
    pdf.close()
    images[0].save(out, "PDF", resolution=dpi, save_all=True, append_images=images[1:])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    if a.out.exists() and any(a.out.rglob("*.pdf")):
        raise SystemExit(f"{a.out} already has PDFs; refusing to overwrite")
    for src in sorted(a.raw.rglob("*.pdf")):
        dst = a.out / src.relative_to(a.raw)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    (a.out / "duplicates").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(a.raw / DUPLICATE[0], a.out / "duplicates" / DUPLICATE[1])
    (a.out / "scanned_imageonly").mkdir(parents=True, exist_ok=True)
    for src, (first, last), name in DERIVED:
        image_only(a.raw / src, first, last, a.out / "scanned_imageonly" / name)
    print(f"prepared {sum(1 for _ in a.out.rglob('*.pdf'))} PDFs in {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
