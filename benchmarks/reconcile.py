"""Combine the segments of an interrupted + resumed benchmark into one summary (B5/B6).

    python benchmarks/reconcile.py --segment benchmarks/results/bench_10k \
        --segment benchmarks/results/bench_10k_resume --ac-switch 2026-12-12T14:11:45+05:30 \
        --out benchmarks/results/bench_10k_final/combined.json

Everything is read from each segment's ingest.log ("job succeeded" lines) and proc.jsonl
(5-second resource samples); nothing is estimated. Pages/chunks are counted where a document was extracted (a lease-recovered job that
resumes only logs the vectors it still had to embed, as "embedded"). Processing time of a segment = first job
start after registration -> last job success. --ac-switch splits samples/jobs at a power-source
change (Windows Kernel-Power event 105): before it the given segment ran on battery.
"""

import argparse
import json
import os
import statistics
from datetime import datetime
from pathlib import Path


def ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def read_log(path: Path) -> dict:
    jobs, reg, first = [], None, None
    for line in open(path, encoding="utf-8", errors="replace"):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        first = first or r.get("ts")
        if r.get("msg") == "registration finished":
            reg = r
        elif r.get("msg") == "job succeeded":
            jobs.append(r)
    return {"first": first, "registration": reg, "jobs": jobs}


def window(jobs: list[dict], start: datetime, end: datetime) -> dict:
    sel = [j for j in jobs if start < ts(j["ts"]) <= end]
    secs = (end - start).total_seconds()
    pages, chunks = sum(j["pages"] for j in sel), sum(j["chunks"] for j in sel)
    return {"start": start.isoformat(), "end": end.isoformat(), "seconds": round(secs, 1), "jobs": len(sel),
            "pages": pages, "chunks": chunks, "embedded": sum(j.get("embedded", 0) for j in sel),
            "ocr_pages": sum(j.get("ocr_pages", 0) for j in sel),
            "docs_per_s": round(len(sel) / secs, 2) if secs else None,
            "pages_per_s": round(pages / secs, 2) if secs else None,
            "chunks_per_s": round(chunks / secs, 2) if secs else None,
            "mean_embed_s_per_job": round(statistics.mean(j["embed_s"] for j in sel), 3) if sel else None,
            "mean_total_s_per_job": round(statistics.mean(j["total_s"] for j in sel), 3) if sel else None}


def resources(path: Path, start: datetime, end: datetime) -> dict:
    rows = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
    rows = [r for r in rows if start <= ts(r["t"]) <= end and r.get("python_processes", 0) >= 2]
    ncpu = os.cpu_count() or 1

    def st(key, scale=1.0):
        xs = sorted(float(r[key]) * scale for r in rows if r.get(key) is not None)
        if not xs:
            return None
        return {"avg": round(statistics.mean(xs), 1), "p95": round(xs[int(0.95 * (len(xs) - 1))], 1),
                "min": round(xs[0], 1), "max": round(xs[-1], 1)}

    return {"samples": len(rows), "system_cpu_pct": st("system_cpu_pct"),
            "available_ram_mb": st("available_ram_mb"), "python_private_mb_total": st("python_private_mb"),
            "python_cpu_pct_of_machine": st("python_cpu_pct_raw", 1 / ncpu),
            "wsl_vm_private_mb": st("wsl_vm_private_mb")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--segment", action="append", required=True)
    ap.add_argument("--ac-switch", help="ISO time the last segment switched from battery to AC")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out: dict = {"segments": [], "power_windows": []}
    total_proc = total_wall = 0.0
    seen: set[int] = set()
    dup_success = 0
    for seg in map(Path, args.segment):
        log = read_log(seg / "ingest.log")
        jobs = log["jobs"]
        for j in jobs:
            dup_success += j["document_id"] in seen
            seen.add(j["document_id"])
        reg = log["registration"]
        start, end = ts(reg["ts"]), ts(jobs[-1]["ts"])
        w = window(jobs, start, end)
        wall = (end - ts(log["first"])).total_seconds()
        total_proc += w["seconds"]
        total_wall += wall
        out["segments"].append({"dir": str(seg), "registration": {k: reg.get(k) for k in (
            "discovered", "registered", "already_known", "duplicates", "invalid", "unreadable", "seconds")},
            "wall_s_to_last_job": round(wall, 1), "processing": w,
            "resources": resources(seg / "proc.jsonl", start, end)})
        if args.ac_switch and seg == Path(args.segment[-1]):
            sw = ts(args.ac_switch)
            out["power_windows"] = [
                {"power": "battery", **window(jobs, start, sw), "resources": resources(seg / "proc.jsonl", start, sw)},
                {"power": "AC", **window(jobs, sw, end), "resources": resources(seg / "proc.jsonl", sw, end)}]
    n = len(seen)
    chunks = sum(s["processing"]["chunks"] for s in out["segments"])
    pages = sum(s["processing"]["pages"] for s in out["segments"])
    out["combined"] = {"distinct_documents_succeeded": n, "documents_succeeded_twice": dup_success,
                       "pages": pages, "chunks": chunks,
                       "embedded": sum(s["processing"]["embedded"] for s in out["segments"]),
                       "ocr_pages": sum(s["processing"]["ocr_pages"] for s in out["segments"]),
                       "processing_s": round(total_proc, 1), "wall_s_excluding_pause": round(total_wall, 1),
                       "docs_per_s": round(n / total_proc, 2), "pages_per_s": round(pages / total_proc, 2),
                       "chunks_per_s": round(chunks / total_proc, 2)}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out["combined"], indent=2))
    for p in out["power_windows"]:
        print(p["power"], {k: p[k] for k in ("seconds", "jobs", "docs_per_s", "chunks_per_s", "mean_embed_s_per_job")},
              "cpu", p["resources"]["system_cpu_pct"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
