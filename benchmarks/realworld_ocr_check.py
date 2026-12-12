"""B7 OCR check: our Tesseract text vs the archive's embedded OCR text, on the same real scan pages,
scored against lines transcribed by hand from the rendered page images.

    python benchmarks/realworld_ocr_check.py --pdf-dir data/realworld/pdfs --db-name docintel_real_bench \
        --results benchmarks/results/realworld

For each reference line: exact = the normalised line occurs in the page text; word recall = share of
the line's words found in the page's words. Normalisation: lower case, letters/digits only, a word
hyphenated across a line ("fre- quent") is re-joined. Read-only.
"""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from docintel.config import Settings  # noqa: E402
from docintel.db import connect  # noqa: E402

TR1135 = ("scanned/naca_tr1135_compressible_flow.pdf", "scanned_imageonly/naca_tr1135_p1-12_imageonly.pdf")
TN1592 = ("scanned/naca_compressible_flow_tables_air.pdf", "scanned_imageonly/naca_flow_tables_air_p1-6_imageonly.pdf")
# (document pair, page, line as printed - transcribed from the rendered page image)
REFERENCE = [
    (TR1135, 1, "EQUATIONS, TABLES, AND CHARTS FOR COMPRESSIBLE FLOW"),
    (TR1135, 1, "By AMES RESEARCH STAFF"),
    (TR1135, 1, "Ames Aeronautical Laboratory Moffett Field, Calif."),
    (TR1135, 2, "This report, which is a revision and extension of NACA TN 1428, presents a compilation of "
                "equations, tables, and charts useful in the analysis of high-speed flow of a compressible fluid."),
    (TR1135, 2, "The practical analysis of compressible flow involves frequent application of a few basic results."),
    (TR1135, 2, "specific heat at constant pressure"),
    (TR1135, 2, "maximum speed obtainable by expanding to zero absolute temperature"),
    (TR1135, 2, "angle of flow deflection across an oblique shock wave"),
    (TN1592, 2, "COMPRESSIBLE FLOW TABLES FOR AIR"),
    (TN1592, 2, "By Marie A. Burcher"),
    (TN1592, 2, "A tabulation is presented of functions of the Mach number which are frequently used in "
                "high-speed aerodynamics."),
    (TN1592, 2, "values of Mach number from 0 to 10.0 in increments of 0.01"),
    (TN1592, 2, "a perfect gas having a specific-heat ratio of 1.400"),
    (TN1592, 2, "computed by Miss Vivien P. Adair of the Fluid and Gas Dynamics Analysis Section"),
    (TN1592, 3, "ratio of specific heats, taken as 1.400"),
    (TN1592, 3, "dynamic pressure, pounds per square foot"),
    (TN1592, 3, "absolute pressure, pounds per square foot"),
    (TN1592, 3, "speed of sound in air"),
]


def norm(t: str) -> str:
    t = re.sub(r"(\w)-\s+(\w)", r"\1\2", t.lower())
    return " ".join(re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", t))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf-dir", required=True)
    ap.add_argument("--db-name", required=True)
    ap.add_argument("--results", required=True)
    a = ap.parse_args()
    assert a.db_name.endswith("_bench")
    s = Settings().model_copy(update={"db_name": a.db_name})
    sha = {f: hashlib.sha256((Path(a.pdf_dir) / f).read_bytes()).hexdigest() for pair in (TR1135, TN1592) for f in pair}
    rows, totals = [], {"embedded": [0, 0.0], "tesseract": [0, 0.0]}
    with connect(s) as c:
        c.execute("SET default_transaction_read_only = on")

        def page_text(f, p):
            r = c.execute("SELECT p.text FROM pages p JOIN documents d ON d.id = p.document_id "
                          "WHERE d.sha256 = %s AND p.page_number = %s", (sha[f], p)).fetchone()
            return norm(r["text"]) if r else ""

        for (orig, derived), page, line in REFERENCE:
            ref = norm(line)
            words = ref.split()
            res = {"page": page, "doc": orig, "line": line}
            for label, f in (("embedded", orig), ("tesseract", derived)):
                text = page_text(f, page)
                bag = set(text.split())
                exact = ref in text
                recall = sum(w in bag for w in words) / len(words)
                res[label] = {"exact": exact, "word_recall": round(recall, 3)}
                totals[label][0] += exact
                totals[label][1] += recall
            rows.append(res)
    n = len(REFERENCE)
    summary = {k: {"lines": n, "exact_lines": v[0], "mean_word_recall": round(v[1] / n, 3)} for k, v in totals.items()}
    Path(a.results, "ocr_check.json").write_text(json.dumps({"summary": summary, "lines": rows}, indent=2), encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    for r in rows:
        print(f"p{r['page']} emb={r['embedded']['word_recall']:.2f}{'*' if r['embedded']['exact'] else ' '} "
              f"tess={r['tesseract']['word_recall']:.2f}{'*' if r['tesseract']['exact'] else ' '} {r['line'][:70]}")
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
