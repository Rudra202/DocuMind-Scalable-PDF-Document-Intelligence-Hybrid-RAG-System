"""Generate a reproducible benchmark corpus of real PDF files (B5).

    python benchmarks/generate_pdfs.py --out data/bench/pdfs --count 10000 --seed 20261212

* Deterministic: the same seed and count give the same documents (text, page counts, needles).
  PDF bytes are also stable (reportlab invariant mode), so SHA-256s are reproducible.
* Five document types (invoice, contract, report, memo, manual), 1-4 pages (~800-1600 chars/page),
  varied vocabulary. 100 sub-folders (exercises recursive discovery).
* `--scanned N` documents are image-only (rendered text, no text layer) -> exercise OCR.
* Every document contains one unique "needle" sentence on a known page:
  "The {project} project reference is {REF} and the responsible engineer is {Name}."
  manifest.jsonl records file, sha256, pages, needle page, REF, project and engineer:
  ground truth for search accuracy (recall@k).
"""

import argparse
import hashlib
import json
import random
import string
import sys
import time

from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab import rl_config

rl_config.invariant = 1  # no timestamps / random ids in PDFs -> reproducible bytes

FIRST = ["Amara", "Bjorn", "Chiara", "Dmitri", "Elena", "Farid", "Greta", "Hiro", "Ines", "Jonas", "Kavya",
         "Lukas", "Maren", "Nikhil", "Olga", "Pavel", "Quinn", "Rosa", "Sven", "Tariq", "Uma", "Viktor",
         "Wanda", "Xavier", "Yara", "Zoltan", "Anika", "Bruno", "Celia", "Dario", "Esme", "Felix"]
LAST = ["Achebe", "Bergstrom", "Castellano", "Dubois", "Eriksen", "Fontaine", "Grieve", "Hartmann", "Ivanova",
        "Jensen", "Kowalski", "Lindqvist", "Moreau", "Nakamura", "Okafor", "Petrov", "Quintero", "Rasmussen",
        "Sandoval", "Takahashi", "Ulrich", "Varga", "Whitfield", "Xu", "Yilmaz", "Zielinski"]
ADJ = ["Amber", "Boreal", "Cobalt", "Dune", "Ember", "Fjord", "Granite", "Harbor", "Indigo", "Juniper",
       "Kestrel", "Lumen", "Meridian", "Nimbus", "Obsidian", "Polar", "Quartz", "Riverside", "Summit",
       "Tidal", "Umbra", "Vertex", "Willow", "Zephyr"]
NOUN = ["Logistics", "Foods", "Robotics", "Textiles", "Energy", "Pharma", "Analytics", "Freight",
        "Ceramics", "Optics", "Marine", "Software", "Holdings", "Agritech", "Metals", "Labs"]
PROJECT = ["Aurora", "Basalt", "Cascade", "Delta", "Equinox", "Falcon", "Glacier", "Helios", "Ion",
           "Jasper", "Kodiak", "Lyra", "Monsoon", "Nova", "Orion", "Pioneer", "Quasar", "Redwood",
           "Sierra", "Tundra", "Unity", "Vanguard", "Wavecrest", "Xenon", "Yukon", "Zenith"]
CITY = ["Leith", "Rotterdam", "Gdansk", "Porto", "Tampere", "Lyon", "Bilbao", "Trieste", "Aarhus", "Ghent",
        "Pune", "Osaka", "Halifax", "Valparaiso", "Mombasa", "Brisbane"]
ITEMS = ["hydraulic pumps", "steel brackets", "server racks", "cold-chain containers", "solar inverters",
         "lab reagents", "optical sensors", "packaging film", "conveyor belts", "battery modules",
         "safety valves", "network switches", "ceramic tiles", "marine rope", "control boards"]
TOPICS = ["quarterly revenue", "warehouse utilisation", "supplier lead times", "defect rates", "energy usage",
          "customer churn", "inventory turnover", "carbon emissions", "maintenance backlog", "training hours"]

SENTENCES = {
    "invoice": [
        "Invoice {num} was issued to {company} on {date} for {qty} units of {item}.",
        "The amount payable is {amount} EUR including VAT at {vat} percent.",
        "Payment is due within {days} days of the invoice date to the account ending {acct}.",
        "Goods were dispatched from the {city} depot by road freight.",
        "Late payment interest of {rate} percent per month applies after the due date.",
        "Please quote the purchase order {po} on all remittance advice.",
        "A credit note will be issued for any {item} returned within {days} days.",
    ],
    "contract": [
        "This supply agreement between {company} and {company2} takes effect on {date}.",
        "Clause {clause} sets a delivery penalty of {rate} percent of order value per day, capped at {cap} percent.",
        "The supplier shall deliver {qty} units of {item} to the {city} site each quarter.",
        "Either party may terminate the agreement with {days} days written notice.",
        "Disputes are resolved by arbitration in {city} under the rules agreed in clause {clause}.",
        "Confidential information must not be disclosed for {years} years after termination.",
        "Prices are fixed for {years} years and reviewed annually against the published index.",
    ],
    "report": [
        "The {topic} review for {company} covers the period ending {date}.",
        "Compared with the previous quarter, {topic} changed by {pct} percent at the {city} site.",
        "The main driver was demand for {item}, which rose to {qty} units.",
        "Management recommends a budget of {amount} EUR to address {topic}.",
        "Data were collected from {qty} records and checked by the internal audit team.",
        "Risks include supplier concentration and exposure to freight costs from {city}.",
        "The next review of {topic} is scheduled for {date}.",
    ],
    "memo": [
        "To all staff at the {city} office: the {topic} policy changes on {date}.",
        "Teams handling {item} must complete the new checklist before each shipment.",
        "Questions should be sent to the operations desk, extension {acct}.",
        "The change follows an audit that found {qty} exceptions in the last quarter.",
        "Overtime for the stocktake is approved up to {days} hours per person.",
        "Visitors must sign in at reception and wear a badge at all times.",
        "Thank you for your cooperation during the transition period.",
    ],
    "manual": [
        "Section {clause}: before servicing the {item}, isolate the power supply.",
        "Replace the filter every {days} days or after {qty} operating hours, whichever comes first.",
        "The torque setting for the mounting bolts is {rate} newton metres.",
        "If the warning lamp flashes {days} times, consult the troubleshooting table.",
        "Store spare parts in a dry area between {vat} and {cap} degrees Celsius.",
        "Calibration must be checked by a technician from the {city} service centre.",
        "Record every inspection in the maintenance log with the date and serial number.",
    ],
}
TITLES = {"invoice": "Invoice", "contract": "Supply Agreement", "report": "Operations Report",
          "memo": "Internal Memo", "manual": "Service Manual"}


def make_ref(rng: random.Random) -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "REF-" + "".join(rng.choice(alphabet) for _ in range(7))


def fill(tpl: str, rng: random.Random, company: str) -> str:
    return tpl.format(
        num=f"INV-{rng.randint(10000, 99999)}", company=company,
        company2=f"{rng.choice(ADJ)} {rng.choice(NOUN)}", date=f"{rng.randint(1, 28)} {rng.choice(['March', 'June', 'September', 'December'])} {rng.randint(2021, 2026)}",
        qty=rng.randint(10, 5000), item=rng.choice(ITEMS), amount=f"{rng.randint(1000, 990000):,}",
        vat=rng.choice([5, 10, 19, 21]), days=rng.choice([7, 14, 30, 45, 60, 90]), acct=rng.randint(1000, 9999),
        city=rng.choice(CITY), rate=round(rng.uniform(0.1, 9.9), 1), po=f"PO-{rng.randint(100000, 999999)}",
        clause=f"{rng.randint(1, 30)}.{rng.randint(1, 9)}", cap=rng.choice([5, 10, 15, 20, 25]),
        years=rng.randint(1, 7), topic=rng.choice(TOPICS), pct=round(rng.uniform(-25, 40), 1),
    )


def build_document(i: int, seed: int) -> dict:
    rng = random.Random(f"{seed}:{i}")
    kind = ["invoice", "contract", "report", "memo", "manual"][i % 5]
    company = f"{rng.choice(ADJ)} {rng.choice(NOUN)} {rng.choice(['Ltd', 'GmbH', 'BV', 'SA', 'Oy', 'AB'])}"
    n_pages = rng.choices([1, 2, 3, 4], weights=[20, 35, 30, 15])[0]
    pages = []
    for _ in range(n_pages):
        target = rng.randint(800, 1600)
        text = []
        while sum(len(s) + 1 for s in text) < target:
            text.append(fill(rng.choice(SENTENCES[kind]), rng, company))
        pages.append(text)
    project = f"{rng.choice(PROJECT)}-{i:05d}"
    engineer = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
    ref = make_ref(rng)
    needle_page = rng.randint(1, n_pages)
    needle = f"The {project} project reference is {ref} and the responsible engineer is {engineer}."
    pages[needle_page - 1].insert(rng.randint(0, len(pages[needle_page - 1])), needle)
    return {"index": i, "kind": kind, "company": company, "title": f"{TITLES[kind]} - {company}",
            "pages": pages, "project": project, "engineer": engineer, "ref": ref,
            "needle_page": needle_page, "needle": needle}


def wrap(sentence: str, width: int = 95) -> list[str]:
    words, lines, cur = sentence.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    return lines + ([cur] if cur else [])


def write_text_pdf(path: Path, doc: dict) -> None:
    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    c.setTitle(doc["title"])
    c.setAuthor(doc["company"])
    for pno, sentences in enumerate(doc["pages"], 1):
        y = 800
        c.setFont("Helvetica-Bold", 12)
        c.drawString(50, y, f"{doc['title']} (page {pno})")
        y -= 24
        c.setFont("Helvetica", 9.5)
        for s in sentences:
            for line in wrap(s):
                c.drawString(50, y, line)
                y -= 13
            y -= 4
        c.showPage()
    c.save()


def write_scanned_pdf(path: Path, doc: dict) -> None:
    from PIL import Image, ImageDraw, ImageFont

    font_path = Path(r"C:\Windows\Fonts\arial.ttf")
    font = ImageFont.truetype(str(font_path), 26) if font_path.is_file() else ImageFont.load_default(size=26)
    imgs = []
    for pno, sentences in enumerate(doc["pages"], 1):
        img = Image.new("L", (1654, 2339), 255)  # A4 at 200 dpi
        d = ImageDraw.Draw(img)
        y = 120
        d.text((120, y), f"{doc['title']} (page {pno})", font=font, fill=0)
        y += 60
        for s in sentences:
            for line in wrap(s, 100):
                d.text((120, y), line, font=font, fill=0)
                y += 36
            y += 10
        imgs.append(img)
    fixed = time.gmtime(1767225600)  # 2026-01-01T00:00:00Z; Pillow stamps "now" otherwise
    imgs[0].save(path, "PDF", resolution=200, save_all=True, append_images=imgs[1:],
                 title=doc["title"], creationDate=fixed, modDate=fixed)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--count", type=int, default=10000)
    ap.add_argument("--scanned", type=int, default=50, help="how many documents are image-only scans")
    ap.add_argument("--seed", type=int, default=20261212)
    args = ap.parse_args()
    if args.out.exists() and any(args.out.iterdir()):
        print(f"refusing to write into non-empty {args.out}", file=sys.stderr)
        return 2
    args.out.mkdir(parents=True, exist_ok=True)
    # Scanned documents are spread evenly through the corpus.
    step = max(1, args.count // max(1, args.scanned))
    scanned = {i for i in range(0, args.count, step)} if args.scanned else set()
    scanned = set(sorted(scanned)[: args.scanned])
    t0 = time.perf_counter()
    manifest = args.out / "manifest.jsonl"
    totals = {"documents": 0, "pages": 0, "scanned_documents": 0, "scanned_pages": 0, "bytes": 0}
    with open(manifest, "w", encoding="utf-8") as mf:
        for i in range(args.count):
            doc = build_document(i, args.seed)
            folder = args.out / f"batch_{i // 100:03d}"
            folder.mkdir(exist_ok=True)
            path = folder / f"{doc['kind']}_{i:05d}.pdf"
            is_scan = i in scanned
            (write_scanned_pdf if is_scan else write_text_pdf)(path, doc)
            data = path.read_bytes()
            totals["documents"] += 1
            totals["pages"] += len(doc["pages"])
            totals["bytes"] += len(data)
            if is_scan:
                totals["scanned_documents"] += 1
                totals["scanned_pages"] += len(doc["pages"])
            mf.write(json.dumps({
                "file": str(path.relative_to(args.out)).replace("\\", "/"), "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data), "kind": doc["kind"], "pages": len(doc["pages"]), "scanned": is_scan,
                "needle_page": doc["needle_page"], "ref": doc["ref"], "project": doc["project"],
                "engineer": doc["engineer"], "needle": doc["needle"],
            }) + "\n")
            if (i + 1) % 1000 == 0:
                print(f"{i + 1} PDFs written ({time.perf_counter() - t0:.0f}s)", flush=True)
    totals["seconds"] = round(time.perf_counter() - t0, 1)
    totals["seed"] = args.seed
    (args.out / "dataset_summary.json").write_text(json.dumps(totals, indent=2), encoding="utf-8")
    print(json.dumps(totals))
    return 0


if __name__ == "__main__":
    sys.exit(main())
