"""B5 benchmark runner: real ingestion of a generated PDF corpus + integrity and search checks.

    python benchmarks/run_benchmark.py --pdf-dir data/bench/pdfs --db-name docintel_bench \
        --data-dir data/bench/data --results benchmarks/results/bench_10k

What it does (nothing is simulated):
 1. Creates/migrates an ISOLATED database (name must end in _bench); refuses a non-empty one
    unless --resume. The application database is only used to run CREATE DATABASE.
 2. Samples Windows CPU/RAM (typeperf: total CPU, available RAM, python* and vmmemWSL
    processes) and `docker stats` for the PostgreSQL container while ingesting.
 3. Runs the normal CLI: `python -m docintel ingest <pdf-dir> --profile <p>` with the real
    fastembed model, OCR enabled, originals copied to a separate data dir.
 4. Measures counts, failures, DB growth (database/table/index sizes), integrity against the
    generator's manifest, and search latency + accuracy (recall@k) for full-text, vector and
    hybrid queries built from each document's unique needle sentence.
Results: <results>/results.json, perf.csv, docker_stats.jsonl, ingest.log, ingest_result.json.
"""

import argparse
import contextlib
import csv
import json
import os
import random
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docintel import migrate  # noqa: E402
from docintel.config import Settings  # noqa: E402
from docintel.db import connect  # noqa: E402

WSL_DOCKER = ["wsl.exe", "-d", "Ubuntu-24.04", "-u", "root", "--", "docker"]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.exists() else 0


def bench_settings(args) -> Settings:
    s = Settings()
    if s.database_url is not None:
        raise SystemExit("unset DOCINTEL_DATABASE_URL for benchmarks")
    return s.model_copy(update={"db_name": args.db_name, "data_dir": Path(args.data_dir).resolve(),
                                "embedder": "fastembed", "ocr_enabled": True})


def ensure_database(args) -> Settings:
    if not args.db_name.endswith("_bench"):
        raise SystemExit("benchmark database name must end with _bench")
    app = Settings()
    if app.db_name == args.db_name:
        raise SystemExit("benchmark database must differ from the application database")
    with connect(app) as admin:
        if not admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (args.db_name,)).fetchone():
            assert args.db_name.replace("_", "").isalnum()
            admin.execute(f'CREATE DATABASE "{args.db_name}"')
    s = bench_settings(args)
    with connect(s) as conn:
        assert conn.execute("SELECT current_database() AS d").fetchone()["d"] == args.db_name
        migrate.migrate_up(conn)
        n = conn.execute("SELECT count(*) AS n FROM documents").fetchone()["n"]
        if n and not args.resume:
            raise SystemExit(f"{args.db_name} already has {n} documents; use --resume or a new name")
    return s


def db_stats(s: Settings) -> dict:
    with connect(s) as c:
        row = c.execute("""
            SELECT pg_database_size(current_database()) AS db_bytes,
                   (SELECT count(*) FROM documents) AS documents,
                   (SELECT count(*) FROM pages) AS pages,
                   (SELECT count(*) FROM chunks) AS chunks,
                   (SELECT count(*) FROM embeddings) AS embeddings,
                   (SELECT count(*) FROM embeddings WHERE is_real) AS real_embeddings
        """).fetchone()
        row["documents_by_status"] = {r["status"]: r["n"] for r in c.execute(
            "SELECT status, count(*) AS n FROM documents GROUP BY status").fetchall()}
        row["ocr_status"] = {r["ocr_status"]: r["n"] for r in c.execute(
            "SELECT ocr_status, count(*) AS n FROM documents GROUP BY ocr_status").fetchall()}
        row["page_status"] = {r["status"]: r["n"] for r in c.execute(
            "SELECT status, count(*) AS n FROM pages GROUP BY status").fetchall()}
        row["jobs"] = {r["status"]: r["n"] for r in c.execute(
            "SELECT status, count(*) AS n FROM ingestion_jobs GROUP BY status").fetchall()}
        row["job_attempts"] = {str(r["attempts"]): r["n"] for r in c.execute(
            "SELECT attempts, count(*) AS n FROM ingestion_jobs GROUP BY attempts").fetchall()}
        row["failed_jobs"] = c.execute(
            "SELECT document_id, error_code, left(last_error, 200) AS err FROM ingestion_jobs "
            "WHERE status = 'failed' LIMIT 50").fetchall()
        row["relations"] = c.execute("""
            SELECT c.relname AS name, c.relkind AS kind, pg_total_relation_size(c.oid) AS total_bytes,
                   pg_relation_size(c.oid) AS main_bytes
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'i')
            ORDER BY pg_total_relation_size(c.oid) DESC LIMIT 25""").fetchall()
    return row


_PROC_PS = r"""
$p = Get-CimInstance Win32_PerfFormattedData_PerfProc_Process |
     Where-Object { $_.Name -like 'python*' -or $_.Name -like 'vmmemWSL*' -or $_.Name -eq '_Total' -or $_.Name -eq 'Idle' }
$os = Get-CimInstance Win32_OperatingSystem
$cpu = (Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'").PercentProcessorTime
$py = $p | Where-Object { $_.Name -like 'python*' }
$vm = $p | Where-Object { $_.Name -like 'vmmemWSL*' }
[pscustomobject]@{
  system_cpu_pct = [double]$cpu
  available_ram_mb = [math]::Round($os.FreePhysicalMemory / 1024, 1)
  python_processes = @($py).Count
  python_private_mb = [math]::Round((($py | Measure-Object WorkingSetPrivate -Sum).Sum) / 1MB, 1)
  python_cpu_pct_raw = [double](($py | Measure-Object PercentProcessorTime -Sum).Sum)
  wsl_vm_private_mb = [math]::Round((($vm | Measure-Object WorkingSetPrivate -Sum).Sum) / 1MB, 1)
  wsl_vm_cpu_pct_raw = [double](($vm | Measure-Object PercentProcessorTime -Sum).Sum)
} | ConvertTo-Json -Compress
"""


class Samplers:
    """Windows process/system sampler (re-enumerates processes every sample, so worker processes
    started later are included) + docker stats for the PostgreSQL container."""

    def __init__(self, out: Path, interval: int = 5) -> None:
        self.out, self.interval = out, interval
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._docker_loop, daemon=True)
        self.proc_thread = threading.Thread(target=self._proc_loop, daemon=True)

    def start(self) -> None:
        self.thread.start()
        self.proc_thread.start()

    def _proc_loop(self) -> None:
        with open(self.out / "proc.jsonl", "a", encoding="utf-8") as f:
            while not self.stop.is_set():
                r = subprocess.run(["powershell", "-NoProfile", "-Command", _PROC_PS],
                                   capture_output=True, text=True)
                if r.returncode == 0 and r.stdout.strip():
                    with contextlib.suppress(json.JSONDecodeError):
                        f.write(json.dumps({"t": now(), **json.loads(r.stdout.strip())}) + "\n")
                        f.flush()
                self.stop.wait(self.interval)

    def _docker_loop(self) -> None:
        with open(self.out / "docker_stats.jsonl", "a", encoding="utf-8") as f:
            while not self.stop.is_set():
                r = subprocess.run([*WSL_DOCKER, "stats", "--no-stream", "--format", "{{json .}}", "docintel-db"],
                                   capture_output=True, text=True)
                if r.returncode == 0 and r.stdout.strip():
                    f.write(json.dumps({"t": now(), **json.loads(r.stdout.strip())}) + "\n")
                    f.flush()
                self.stop.wait(30)

    def finish(self) -> None:
        self.stop.set()
        self.thread.join(timeout=60)
        self.proc_thread.join(timeout=60)


def summarize_perf(path: Path) -> dict:
    """avg / p95 / max of each sampled metric. CPU of processes is reported as % of the whole
    machine (Windows per-process % is per logical CPU, so it is divided by the CPU count)."""
    if not path.exists():
        return {}
    rows = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
    busy = [r for r in rows if r.get("python_processes", 0) >= 2]  # while workers were running
    rows = busy or rows
    if not rows:
        return {}
    ncpu = os.cpu_count() or 1

    def stats(key, scale=1.0):
        xs = [float(r[key]) * scale for r in rows if r.get(key) is not None]
        if not xs:
            return None
        return {"avg": round(statistics.mean(xs), 1), "p95": round(sorted(xs)[int(0.95 * (len(xs) - 1))], 1),
                "max": round(max(xs), 1)}

    return {"samples": len(rows), "logical_cpus": ncpu,
            "system_cpu_pct": stats("system_cpu_pct"), "available_ram_mb": stats("available_ram_mb"),
            "python_processes": stats("python_processes"), "python_private_mb_total": stats("python_private_mb"),
            "python_cpu_pct_of_machine": stats("python_cpu_pct_raw", 1 / ncpu),
            "wsl_vm_private_mb": stats("wsl_vm_private_mb"),
            "wsl_vm_cpu_pct_of_machine": stats("wsl_vm_cpu_pct_raw", 1 / ncpu)}


def run_ingest(args, s: Settings, out: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if k != "DOCINTEL_DATABASE_URL"}
    env.update({"PYTHONPATH": str(ROOT / "src"), "DOCINTEL_DB_NAME": args.db_name,
                "DOCINTEL_DATA_DIR": str(Path(args.data_dir).resolve()), "DOCINTEL_EMBEDDER": "fastembed",
                "DOCINTEL_OCR_ENABLED": "true", "DOCINTEL_LOCAL_ONLY": "true", "HF_HUB_OFFLINE": "1"})
    cmd = [sys.executable, "-m", "docintel", "--log-level", "INFO", "ingest", str(Path(args.pdf_dir).resolve()),
           "--profile", args.profile]
    if args.limit:
        cmd += ["--limit", str(args.limit)]
    t0 = time.perf_counter()
    with open(out / "ingest.log", "w", encoding="utf-8") as err, open(out / "ingest_result.json", "w", encoding="utf-8") as so:
        rc = subprocess.run(cmd, env=env, cwd=ROOT, stdout=so, stderr=err).returncode
    wall = time.perf_counter() - t0
    reg_s = None
    for line in open(out / "ingest.log", encoding="utf-8", errors="replace"):
        if '"registration finished"' in line:
            with contextlib.suppress(Exception):
                reg_s = json.loads(line)["seconds"]
    return {"exit_code": rc, "wall_s": round(wall, 1), "registration_s": reg_s, "command": " ".join(cmd[1:])}


def load_manifest(pdf_dir: Path) -> list[dict]:
    return [json.loads(l) for l in open(pdf_dir / "manifest.jsonl", encoding="utf-8")]


def integrity(s: Settings, manifest: list[dict], limit: int | None) -> dict:
    expected = manifest[:limit] if limit else manifest
    with connect(s) as c:
        docs = {r["sha256"]: r for r in c.execute(
            "SELECT sha256, status, page_count, chunk_count, ocr_status FROM documents").fetchall()}
        crossing = c.execute("""SELECT count(*) AS n FROM chunks ch JOIN pages p ON p.id = ch.page_id
                               WHERE substr(p.text, ch.char_start + 1, ch.char_end - ch.char_start) <> ch.text""").fetchone()["n"]
        dims = c.execute("SELECT min(vector_dims(embedding)) AS lo, max(vector_dims(embedding)) AS hi FROM embeddings").fetchone()
        missing_emb = c.execute("""SELECT count(*) AS n FROM chunks ch WHERE NOT EXISTS
                                   (SELECT 1 FROM embeddings e WHERE e.chunk_id = ch.id)""").fetchone()["n"]
        fake = c.execute("SELECT count(*) AS n FROM embeddings WHERE NOT is_real").fetchone()["n"]
    missing = [m["file"] for m in expected if m["sha256"] not in docs]
    page_mismatch = [m["file"] for m in expected if m["sha256"] in docs and docs[m["sha256"]]["page_count"] != m["pages"]]
    not_completed = [m["file"] for m in expected if m["sha256"] in docs and docs[m["sha256"]]["status"] != "completed"]
    scans = [m for m in expected if m["scanned"]]
    scans_ocr_ok = sum(1 for m in scans if docs.get(m["sha256"], {}).get("ocr_status") == "completed")
    text_docs_with_ocr = sum(1 for m in expected if not m["scanned"]
                             and docs.get(m["sha256"], {}).get("ocr_status") not in ("not_needed", None))
    return {"expected_documents": len(expected), "documents_found": len(expected) - len(missing),
            "missing": missing[:20], "page_count_mismatch": page_mismatch[:20], "not_completed": not_completed[:20],
            "chunks_crossing_pages": crossing, "chunks_without_embedding": missing_emb, "fake_embeddings": fake,
            "embedding_dims": f"{dims['lo']}-{dims['hi']}", "scanned_documents": len(scans),
            "scanned_ocr_completed": scans_ocr_ok, "text_documents_that_triggered_ocr": text_docs_with_ocr}


def pct(xs, p):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(p * (len(xs) - 1)))], 2) if xs else None


def search_bench(s: Settings, manifest: list[dict], limit: int | None, n: int, seed: int) -> dict:
    from docintel.embeddings import create_embedder
    from docintel.search import SearchService

    expected = manifest[:limit] if limit else manifest
    sample = random.Random(seed).sample(expected, min(n, len(expected)))
    embedder = create_embedder(s.model_copy(update={"local_only": True}), threads=s.api_embedding_threads)
    out: dict = {"queries_per_mode": len(sample)}
    with connect(s) as conn:
        svc = SearchService(s, lambda: contextlib.nullcontext(conn), lambda: embedder)
        sha_by_doc = {r["id"]: r["sha256"] for r in conn.execute("SELECT id, sha256 FROM documents").fetchall()}
        svc.search("warm up the model and caches", top_k=10)
        cases = {
            "fts_exact_ref": ("fts", lambda m: m["ref"]),
            "hybrid_question": ("hybrid", lambda m: f"Who is the responsible engineer for the {m['project']} project?"),
            "vector_question": ("vector", lambda m: f"Who is the responsible engineer for the {m['project']} project?"),
            "hybrid_ref_and_words": ("hybrid", lambda m: f"project reference {m['ref']}"),
            # Diagnostic upper bound for the vector path: the document's own needle sentence.
            "vector_needle_sentence": ("vector", lambda m: m["needle"]),
        }
        for name, (mode, make_q) in cases.items():
            lat, hit1, hit5, hit10, doc_hit10, rr = [], 0, 0, 0, 0, 0.0
            for m in sample:
                t = time.perf_counter()
                resp = svc.search(make_q(m), top_k=10, mode=mode)
                lat.append((time.perf_counter() - t) * 1000)
                pos = [i for i, r in enumerate(resp.results)
                       if sha_by_doc.get(r.document_id) == m["sha256"] and r.page_number == m["needle_page"]]
                doc_pos = [i for i, r in enumerate(resp.results) if sha_by_doc.get(r.document_id) == m["sha256"]]
                hit1 += bool(pos and pos[0] == 0)
                hit5 += bool(pos and pos[0] < 5)
                hit10 += bool(pos)
                doc_hit10 += bool(doc_pos)
                rr += 1 / (pos[0] + 1) if pos else 0.0  # reciprocal rank of the right page, 0 if not in top 10
            k = len(sample)
            out[name] = {"mode": mode, "recall@1": round(hit1 / k, 4), "recall@5": round(hit5 / k, 4),
                         "recall@10": round(hit10 / k, 4), "doc_recall@10": round(doc_hit10 / k, 4),
                         "mrr@10": round(rr / k, 4),
                         "latency_ms": {"p50": pct(lat, 0.5), "p95": pct(lat, 0.95), "max": round(max(lat), 2)},
                         "example_query": make_q(sample[0])}
        qv = conn.execute("SELECT embedding::text AS v FROM embeddings LIMIT 1").fetchone()["v"]
        plan = "\n".join(r["QUERY PLAN"] for r in conn.execute(
            "EXPLAIN SELECT chunk_id FROM embeddings ORDER BY embedding <=> %s::vector LIMIT 40", (qv,)
        ).fetchall())
        out["vector_plan"] = plan.replace(qv, "<query vector>")
        out["vector_plan_uses_hnsw"] = "embeddings_hnsw_cosine_idx" in plan
        plan = "\n".join(r["QUERY PLAN"] for r in conn.execute(
            "EXPLAIN SELECT id FROM chunks WHERE tsv @@ websearch_to_tsquery('english', 'responsible engineer')").fetchall())
        out["fts_plan_uses_gin"] = "chunks_tsv_idx" in plan
    return out


def evaluate_only(args) -> int:
    out = Path(args.results)
    out.mkdir(parents=True, exist_ok=True)
    s = ensure_database(args)
    manifest = load_manifest(Path(args.pdf_dir))
    result: dict = {"started": now(), "args": vars(args), "db": db_stats(s),
                    "data_dir_bytes": dir_size(Path(args.data_dir))}
    result["integrity"] = integrity(s, manifest, args.limit)
    result["search"] = search_bench(s, manifest, args.limit, args.search_queries, args.seed)
    result["finished"] = now()
    (out / "evaluation.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("integrity",)}, indent=2, default=str))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pdf-dir", required=True)
    ap.add_argument("--db-name", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--results", required=True)
    ap.add_argument("--profile", default="performance", choices=["performance", "light"])
    ap.add_argument("--limit", type=int, default=None, help="ingest only the first N PDFs (pilot)")
    ap.add_argument("--search-queries", type=int, default=200)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--evaluate-only", action="store_true",
                    help="no ingestion: re-run counts, integrity and search on the existing database "
                         "(writes <results>/evaluation.json)")
    args = ap.parse_args()
    if args.evaluate_only:
        args.resume = True
        return evaluate_only(args)
    out = Path(args.results)
    out.mkdir(parents=True, exist_ok=True)
    result: dict = {"started": now(), "args": vars(args)}
    with contextlib.suppress(Exception):
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "(Get-CimInstance Win32_Battery).BatteryStatus"], capture_output=True, text=True)
        result["battery_status"] = r.stdout.strip()  # 1 = on battery, 2 = on AC
    s = ensure_database(args)
    manifest = load_manifest(Path(args.pdf_dir))
    result["dataset"] = json.loads((Path(args.pdf_dir) / "dataset_summary.json").read_text())
    result["before"] = {"db": db_stats(s), "data_dir_bytes": dir_size(Path(args.data_dir))}
    (out / "results.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")

    samplers = Samplers(out)
    samplers.start()
    try:
        result["ingest"] = run_ingest(args, s, out)
    finally:
        samplers.finish()
    with contextlib.suppress(Exception):
        result["ingest"]["cli_output"] = json.loads((out / "ingest_result.json").read_text(encoding="utf-8"))
    result["after"] = {"db": db_stats(s), "data_dir_bytes": dir_size(Path(args.data_dir))}
    a, b = result["after"]["db"], result["before"]["db"]
    wall = result["ingest"]["wall_s"]
    result["throughput"] = {
        "documents_per_s": round((a["documents"] - b["documents"]) / wall, 2),
        "pages_per_s": round((a["pages"] - b["pages"]) / wall, 2),
        "chunks_per_s": round((a["chunks"] - b["chunks"]) / wall, 2),
        "db_growth_bytes": a["db_bytes"] - b["db_bytes"],
    }
    result["resources"] = summarize_perf(out / "proc.jsonl")
    (out / "results.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    result["integrity"] = integrity(s, manifest, args.limit)
    (out / "results.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    result["search"] = search_bench(s, manifest, args.limit, args.search_queries, args.seed)
    result["finished"] = now()
    (out / "results.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("ingest", "throughput", "integrity")}, indent=2, default=str))
    return 0 if result["ingest"]["exit_code"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
