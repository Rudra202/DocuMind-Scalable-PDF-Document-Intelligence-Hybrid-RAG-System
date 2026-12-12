"""Render the measured benchmark tables (Markdown) from a run's results.json - no hand copying.

    python benchmarks/report.py benchmarks/results/bench_10k > benchmarks/results/bench_10k/report.md
"""

import json
import sys
from pathlib import Path


def mb(b):
    return f"{b / 1024 / 1024:,.1f} MB"


def fmt_stat(d, unit=""):
    if not d:
        return "not recorded"
    return f"avg {d['avg']:,}{unit} · p95 {d['p95']:,}{unit} · max {d['max']:,}{unit}"


def main(run_dir: str) -> int:
    run = Path(run_dir)
    r = json.loads((run / "results.json").read_text(encoding="utf-8"))
    a, b = r["after"]["db"], r["before"]["db"]
    ing, thr, integ, res, se = r["ingest"], r["throughput"], r["integrity"], r.get("resources", {}), r.get("search", {})
    cli = ing.get("cli_output", {})
    reg, proc = cli.get("registration", {}), cli.get("processing", {})
    ds = r["dataset"]
    out = []
    w = out.append
    w(f"### Run `{run.name}` — started {r['started']}, finished {r.get('finished', 'n/a')}")
    w("")
    w("| Dataset | |")
    w("|---|---|")
    w(f"| PDF files | {ds['documents']:,} ({ds['scanned_documents']} image-only scans) |")
    w(f"| Pages in files | {ds['pages']:,} ({ds['scanned_pages']} scanned) |")
    w(f"| Size | {mb(ds['bytes'])} · generator seed {ds['seed']} · generated in {ds['seconds']} s |")
    w("")
    w("| Ingestion (real pipeline, `python -m docintel ingest --profile "
      f"{r['args']['profile']}`) | |")
    w("|---|---|")
    w(f"| Exit code | {ing['exit_code']} |")
    w(f"| Wall time (registration + processing) | **{ing['wall_s']:,} s ({ing['wall_s'] / 60:.1f} min)** |")
    w(f"| Registration (validate, SHA-256, copy, insert) | {ing.get('registration_s')} s |")
    w(f"| Registered / duplicates / already known / invalid / unreadable | {reg.get('registered')} / "
      f"{reg.get('duplicates')} / {reg.get('already_known')} / {reg.get('invalid')} / {reg.get('unreadable')} |")
    w(f"| Jobs succeeded / failed (this run) | {proc.get('succeeded')} / {proc.get('failed')} |")
    w(f"| Job attempts histogram | {a['job_attempts']} |")
    w(f"| Throughput (whole run) | **{thr['documents_per_s']} docs/s · {thr['pages_per_s']} pages/s · "
      f"{thr['chunks_per_s']} chunks/s** (= embeddings/s) |")
    w("")
    w("| Database after the run | |")
    w("|---|---|")
    w(f"| documents / pages / chunks / embeddings (real) | {a['documents']:,} / {a['pages']:,} / {a['chunks']:,} / "
      f"{a['embeddings']:,} ({a['real_embeddings']:,}) |")
    w(f"| documents by status | {a['documents_by_status']} |")
    w(f"| OCR status | {a['ocr_status']} · page status {a['page_status']} |")
    w(f"| Database size | {mb(b['db_bytes'])} → {mb(a['db_bytes'])} (growth {mb(thr['db_growth_bytes'])}) |")
    w(f"| Stored originals (data dir) | {mb(r['after']['data_dir_bytes'])} |")
    w("")
    w("| Largest relations | total | main |")
    w("|---|---|---|")
    for rel in a["relations"][:10]:
        w(f"| {rel['name']} ({'table' if rel['kind'] == 'r' else 'index'}) | {mb(rel['total_bytes'])} | {mb(rel['main_bytes'])} |")
    w("")
    w(f"| Resources while workers ran ({res.get('samples', 0)} samples, {res.get('logical_cpus')} logical CPUs) | |")
    w("|---|---|")
    w(f"| System CPU | {fmt_stat(res.get('system_cpu_pct'), ' %')} |")
    w(f"| Python processes (count) | {fmt_stat(res.get('python_processes'))} |")
    w(f"| Python private memory (all processes) | {fmt_stat(res.get('python_private_mb_total'), ' MB')} |")
    w(f"| Python CPU (% of machine) | {fmt_stat(res.get('python_cpu_pct_of_machine'), ' %')} |")
    w(f"| WSL VM (PostgreSQL) private memory | {fmt_stat(res.get('wsl_vm_private_mb'), ' MB')} |")
    w(f"| WSL VM CPU (% of machine) | {fmt_stat(res.get('wsl_vm_cpu_pct_of_machine'), ' %')} |")
    w(f"| Free RAM | {fmt_stat(res.get('available_ram_mb'), ' MB')} |")
    w("")
    w("| Integrity vs generator manifest | |")
    w("|---|---|")
    for k in ("expected_documents", "documents_found", "missing", "page_count_mismatch", "not_completed",
              "chunks_crossing_pages", "chunks_without_embedding", "fake_embeddings", "embedding_dims",
              "scanned_documents", "scanned_ocr_completed", "text_documents_that_triggered_ocr"):
        w(f"| {k} | {integ.get(k)} |")
    w("")
    if se:
        w(f"| Search ({se['queries_per_mode']} sampled documents per case, top_k=10, in-process service) | "
          "recall@1 | recall@5 | recall@10 | MRR@10 | doc recall@10 | p50 ms | p95 ms |")
        w("|---|---|---|---|---|---|---|---|")
        for name, v in se.items():
            if isinstance(v, dict) and "recall@1" in v:
                w(f"| {name} ({v['mode']}): `{v['example_query']}` | {v['recall@1']} | {v['recall@5']} | "
                  f"{v['recall@10']} | {v.get('mrr@10', 'n/a')} | {v['doc_recall@10']} | {v['latency_ms']['p50']} | {v['latency_ms']['p95']} |")
        w("")
        w(f"Plans: vector query uses HNSW = **{se.get('vector_plan_uses_hnsw')}**, full-text uses GIN = "
          f"**{se.get('fts_plan_uses_gin')}** (default planner settings).")
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
