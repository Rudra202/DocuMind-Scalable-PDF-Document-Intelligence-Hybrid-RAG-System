"""Build benchmarks/realworld_qrels_v3.jsonl from the v2 questions (unchanged) + realworld_qrels_v3_spec.py.

    python benchmarks/realworld_qrels_build.py --raw data/realworld/raw --sheets benchmarks/results/realworld/qrels_v3_sheets

Relevant pages come only from the ORIGINAL PDFs (pattern scan of every page in scope) plus pages confirmed
visually; search output is never used. For every answerable question the first match is cropped from the
rendered page (110 dpi) into contact sheets (8 per image) for visual verification. Unanswerable questions
must have zero matches for their key terms anywhere in the corpus, otherwise the build fails.
"""

import argparse
import json
import re
import sys
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))
import realworld_qrels_v3_spec as spec  # noqa: E402

V2 = ROOT / "benchmarks" / "realworld_qrels.jsonl"
V3 = ROOT / "benchmarks" / "realworld_qrels_v3.jsonl"


def clean_with_map(raw: str) -> tuple[str, list[int]]:
    """Remove U+FFFE and collapse whitespace; keep a map from cleaned index to raw index."""
    out, idx, prev_space = [], [], False
    for i, ch in enumerate(raw):
        if ch == "￾":
            continue
        if ch.isspace():
            if prev_space:
                continue
            ch, prev_space = " ", True
        else:
            prev_space = False
        out.append(ch)
        idx.append(i)
    return "".join(out), idx


class Doc:
    def __init__(self, path: Path):
        self.pdf = pdfium.PdfDocument(str(path))
        self.pages = []
        for i in range(len(self.pdf)):
            tp = self.pdf[i].get_textpage()
            raw = tp.get_text_range()
            self.pages.append((tp, raw, *clean_with_map(raw)))

    def matches(self, rx: re.Pattern) -> list[int]:
        return [i + 1 for i, (_, _, txt, _) in enumerate(self.pages) if rx.search(txt)]

    def crop(self, page: int, rx: re.Pattern, dpi: int = 110) -> Image.Image:
        tp, raw, txt, idx = self.pages[page - 1]
        m = rx.search(txt)
        boxes = [tp.get_charbox(idx[j]) for j in range(m.start(), max(m.start() + 1, m.end()))]
        boxes = [b for b in boxes if b[2] > b[0]]
        pg = self.pdf[page - 1]
        w, h = pg.get_size()
        img = pg.render(scale=dpi / 72).to_pil().convert("RGB")
        s = dpi / 72
        if boxes:
            x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
            x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
            box = (x0 * s, (h - y1) * s, x1 * s, (h - y0) * s)
            ImageDraw.Draw(img).rectangle(box, outline=(255, 0, 0), width=3)
            cy = (box[1] + box[3]) / 2
            return img.crop((0, max(0, cy - 110), img.width, min(img.height, cy + 110)))
        return img.crop((0, 0, img.width, 220))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True, type=Path)
    ap.add_argument("--sheets", required=True, type=Path)
    a = ap.parse_args()
    files = sorted(p.relative_to(a.raw).as_posix() for p in a.raw.rglob("*.pdf"))
    docs: dict[str, Doc] = {}

    def doc(f):
        if f not in docs:
            docs[f] = Doc(a.raw / f)
        return docs[f]

    rows = [json.loads(line) for line in open(V2, encoding="utf-8")]  # v2 carried over unchanged
    crops, problems = [], []
    for qid, cat, kind, query, scope, pattern in spec.Q:
        rx = re.compile(pattern, re.I)
        scope_files = files if scope == ["*"] else scope
        hits = {f: doc(f).matches(rx) for f in scope_files}
        hits = {f: p for f, p in hits.items() if p}
        for f, pages in spec.VISUAL.get(qid, {}).items():
            hits[f] = sorted(set(hits.get(f, [])) | set(pages))
        for f, pages in getattr(spec, "EXCLUDE", {}).get(qid, {}).items():
            hits[f] = [x for x in hits.get(f, []) if x not in pages]
        hits = {f: p for f, p in hits.items() if p}
        if kind == "unanswerable":
            if hits:
                problems.append(f"{qid}: unanswerable but key terms found: {hits}")
            rows.append({"id": qid, "category": cat, "kind": kind, "query": query, "relevant": [],
                         "evidence": f"no page of the 26 originals matches /{pattern}/ (scanned {len(files)} PDFs)"})
            continue
        if not hits:
            problems.append(f"{qid}: no page matches /{pattern}/ in {scope_files}")
            continue
        relevant = [{"file": f, "pages": p} for f, p in hits.items()]
        for f, p in list(hits.items()):
            if f in spec.DERIVED:
                dfile, n = spec.DERIVED[f]
                dp = [x for x in p if x <= n]
                if dp:
                    relevant.append({"file": dfile, "pages": dp})
        first_f, first_p = next(iter(hits.items()))
        how = "visual" if qid in spec.VISUAL else "pattern"
        rows.append({"id": qid, "category": cat, "kind": kind, "query": query, "relevant": relevant,
                     "evidence": f"/{pattern}/ matched: " + "; ".join(f"{f} p{p}" for f, p in hits.items()),
                     "verified": how})
        if how == "pattern":
            crops.append((qid, first_f, first_p[0], rx))
    if problems:
        print("\n".join(problems))
        return 1
    with open(V3, "w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    a.sheets.mkdir(parents=True, exist_ok=True)
    for k in range(0, len(crops), 8):
        imgs = []
        for qid, f, p, rx in crops[k:k + 8]:
            im = doc(f).crop(p, rx)
            lab = Image.new("RGB", (im.width, 26), (255, 255, 200))
            ImageDraw.Draw(lab).text((6, 6), f"{qid}  {f}  p{p}", fill=(0, 0, 0))
            imgs += [lab, im.resize((im.width, im.height))]
        width = max(i.width for i in imgs)
        sheet = Image.new("RGB", (width, sum(i.height for i in imgs)), "white")
        y = 0
        for i in imgs:
            sheet.paste(i, (0, y))
            y += i.height
        sheet.thumbnail((1000, 4000))
        sheet.save(a.sheets / f"sheet_{k // 8 + 1:02d}.png")
    from collections import Counter
    print(f"v3: {len(rows)} questions ({len(rows) - len(spec.Q)} from v2 + {len(spec.Q)} new); "
          f"{len(crops)} crops in {(len(crops) + 7) // 8} sheets")
    print("by category:", dict(Counter(r["category"] for r in rows)))
    print("by kind:", dict(Counter(r.get("kind", "keyword") for r in rows)))
    print("questions with >1 relevant page:", sum(1 for r in rows if sum(len(x["pages"]) for x in r["relevant"]) > 1),
          "| with >1 relevant document:", sum(1 for r in rows if len({x["file"] for x in r["relevant"]}) > 1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
