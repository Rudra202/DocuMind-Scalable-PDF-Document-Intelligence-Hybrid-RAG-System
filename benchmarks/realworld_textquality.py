"""B8 evidence for an OCR fallback on low-quality text layers (read-only on the database).

    python benchmarks/realworld_textquality.py --pdf-dir data/realworld/pdfs --db-name docintel_real_bench \
        --results benchmarks/results/realworld [--ocr-docs scanned/naca_hypergeometric_tables.pdf ...]

Text-quality score of a page = share of its alphabetic words (>= 3 letters) that are whole words in
the embedding model's own WordPiece vocabulary (models/.../tokenizer.json; nothing new installed).
Garbled OCR ("TABLESOFIIYI?ERGEOMETRIC", "ByVeraHuckel") scores low; clean prose scores high.

1. Scores every stored page (born-digital vs archive-OCR scans vs our Tesseract pages).
2. For the --ocr-docs, re-OCRs every page with the project's Tesseract engine (300 dpi) and compares
   the score of our OCR text with the stored (embedded) text, page by page.
"""

import argparse
import hashlib
import json
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from docintel.config import Settings  # noqa: E402
from docintel.db import connect  # noqa: E402
from docintel.extraction import normalize_text  # noqa: E402
from docintel.ocr import create_ocr_engine, ocr_pages  # noqa: E402

_ALPHA = re.compile(r"[A-Za-z]{3,}")


def load_vocab() -> set[str]:
    from docintel.textquality import load_vocabulary  # the embedding model's tokenizer (not a reranker's)
    s = Settings()
    return set(load_vocabulary(str(s.model_cache_dir), s.embedding_model) or ())


def quality(text: str, vocab: set[str]) -> tuple[float | None, int]:
    words = _ALPHA.findall(text)
    if len(words) < 10:
        return None, len(words)  # too little text to judge
    return sum(w.lower() in vocab for w in words) / len(words), len(words)


def dist(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    return {"pages": len(xs), "p10": round(xs[len(xs) // 10], 3), "median": round(statistics.median(xs), 3),
            "min": round(xs[0], 3), "below_0.6": sum(x < 0.6 for x in xs), "below_0.7": sum(x < 0.7 for x in xs)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf-dir", required=True)
    ap.add_argument("--db-name", required=True)
    ap.add_argument("--results", required=True)
    ap.add_argument("--ocr-docs", nargs="*", default=[])
    a = ap.parse_args()
    assert a.db_name.endswith("_bench")
    vocab = load_vocab()
    s = Settings().model_copy(update={"db_name": a.db_name})
    pdf_dir = Path(a.pdf_dir)
    sha_to_file = {}
    for p in sorted(pdf_dir.rglob("*.pdf")):
        sha_to_file.setdefault(hashlib.sha256(p.read_bytes()).hexdigest(), p.relative_to(pdf_dir).as_posix())
    with connect(s) as c:
        c.execute("SET default_transaction_read_only = on")
        rows = c.execute("SELECT d.sha256, p.page_number, p.status, p.text FROM pages p "
                         "JOIN documents d ON d.id = p.document_id ORDER BY d.id, p.page_number").fetchall()
    groups: dict[str, list] = {"born_digital": [], "archive_ocr_scans": [], "our_tesseract": []}
    per_page = []
    for r in rows:
        f = sha_to_file.get(r["sha256"], "?")
        q, n = quality(r["text"], vocab)
        g = ("our_tesseract" if r["status"] == "ocr_completed"
             else "archive_ocr_scans" if f.startswith("scanned/") else "born_digital")
        groups[g].append(q)
        per_page.append({"file": f, "page": r["page_number"], "group": g, "quality": q, "words": n})
    out = {"vocab_words": len(vocab), "groups": {g: dist(v) for g, v in groups.items()}}
    worst = sorted((p for p in per_page if p["quality"] is not None and p["group"] == "born_digital"),
                   key=lambda p: p["quality"])[:8]
    out["lowest_born_digital_pages"] = worst
    if a.ocr_docs:
        engine = create_ocr_engine(Settings().model_copy(update={"ocr_enabled": True}))
        stored = {(p["file"], p["page"]): p for p in per_page}
        comp = []
        for f in a.ocr_docs:
            n_pages = sum(1 for p in per_page if p["file"] == f)
            for res in ocr_pages(pdf_dir / f, list(range(1, n_pages + 1)), engine, dpi=300):
                if res.error:
                    continue
                qn, _ = quality(normalize_text(res.text), vocab)
                old = stored[(f, res.page_number)]["quality"]
                comp.append({"file": f, "page": res.page_number, "embedded": old, "tesseract": qn,
                             "seconds": getattr(res, "seconds", None)})
        both = [x for x in comp if x["embedded"] is not None and x["tesseract"] is not None]
        out["reocr"] = {
            "pages": len(comp), "comparable": len(both),
            "tesseract_better": sum(x["tesseract"] > x["embedded"] for x in both),
            "embedded_better": sum(x["tesseract"] < x["embedded"] for x in both),
            "median_embedded": round(statistics.median(x["embedded"] for x in both), 3) if both else None,
            "median_tesseract": round(statistics.median(x["tesseract"] for x in both), 3) if both else None,
            "low_pages_<0.6": [x for x in both if x["embedded"] < 0.6],
            "per_doc": {f: {"pages": len([x for x in both if x["file"] == f]),
                            "median_embedded": round(statistics.median([x["embedded"] for x in both if x["file"] == f]), 3),
                            "median_tesseract": round(statistics.median([x["tesseract"] for x in both if x["file"] == f]), 3)}
                        for f in a.ocr_docs if any(x["file"] == f for x in both)},
            "per_page": comp}
    Path(a.results, "textquality.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "reocr"}, indent=1, default=str)[:2500])
    if "reocr" in out:
        print(json.dumps({k: v for k, v in out["reocr"].items() if k not in ("per_page", "low_pages_<0.6")}, indent=1))
        for x in out["reocr"]["low_pages_<0.6"][:12]:
            print("low:", x["file"].split("/")[-1], "p", x["page"], "embedded", round(x["embedded"], 3), "tesseract", x["tesseract"] and round(x["tesseract"], 3))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
