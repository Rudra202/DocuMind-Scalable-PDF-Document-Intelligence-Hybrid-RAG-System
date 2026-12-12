"""B7 real-world validation: ingest public PDFs into an isolated database and evaluate search
against manually judged queries.

    # 1. ingest with the normal CLI pipeline (real model, OCR on) + resource sampling
    python benchmarks/realworld_eval.py ingest --pdf-dir data/realworld/pdfs \
        --db-name docintel_real_bench --data-dir data/realworld/data --results benchmarks/results/realworld
    # 2. per-document extraction report
    python benchmarks/realworld_eval.py stats --pdf-dir data/realworld/pdfs --db-name docintel_real_bench \
        --results benchmarks/results/realworld
    # 3. search quality + latency (in-process) against benchmarks/realworld_qrels.jsonl
    python benchmarks/realworld_eval.py evaluate --pdf-dir data/realworld/pdfs --db-name docintel_real_bench \
        --results benchmarks/results/realworld
    # 4. the same queries through the HTTP API (server started separately on 127.0.0.1)
    python benchmarks/realworld_eval.py api --pdf-dir data/realworld/pdfs --db-name docintel_real_bench \
        --results benchmarks/results/realworld --url http://127.0.0.1:8010

Ground truth (benchmarks/realworld_qrels.jsonl) was written by reading the rendered pages, not
from search output: each line has the query, the relevant (file, pages) and a short evidence quote.
A query is a hit when a result's document SHA-256 and page number match a relevant page.
"""

import argparse
import contextlib
import json
import statistics
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "benchmarks"))

from run_benchmark import Samplers, db_stats, ensure_database, now, run_ingest, summarize_perf  # noqa: E402

from docintel.db import connect  # noqa: E402

QRELS = ROOT / "benchmarks" / "realworld_qrels.jsonl"
MODES = ("fts", "vector", "hybrid")


def pct(xs, p):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(p * (len(xs) - 1)))], 2) if xs else None


def file_sha(pdf_dir: Path) -> dict[str, str]:
    import hashlib
    return {p.relative_to(pdf_dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(pdf_dir.rglob("*.pdf"))}


def settings_for(args):
    args.resume = True
    return ensure_database(args)


def cmd_ingest(args) -> int:
    out = Path(args.results)
    out.mkdir(parents=True, exist_ok=True)
    args.resume = False
    s = ensure_database(args)
    args.limit = None
    result = {"started": now(), "args": vars(args), "before": db_stats(s)}
    samplers = Samplers(out)
    samplers.start()
    try:
        result["ingest"] = run_ingest(args, s, out)
    finally:
        samplers.finish()
    with contextlib.suppress(Exception):
        result["ingest"]["cli_output"] = json.loads((out / "ingest_result.json").read_text(encoding="utf-8"))
    result["after"] = db_stats(s)
    result["resources"] = summarize_perf(out / "proc.jsonl")
    result["finished"] = now()
    (out / "ingest.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("ingest",)}, indent=2, default=str))
    return 0 if result["ingest"]["exit_code"] == 0 else 1


def cmd_stats(args) -> int:
    s = settings_for(args)
    shas = file_sha(Path(args.pdf_dir))
    by_sha: dict[str, list[str]] = {}
    for f, h in shas.items():
        by_sha.setdefault(h, []).append(f)
    with connect(s) as c:
        c.execute("SET default_transaction_read_only = on")
        docs = c.execute("""
            SELECT d.id, d.sha256, d.status, d.page_count, d.chunk_count, d.ocr_status,
                   (SELECT count(*) FROM document_sources ds WHERE ds.document_id = d.id) AS sources,
                   (SELECT count(*) FROM embeddings e JOIN chunks ch ON ch.id = e.chunk_id
                     WHERE ch.document_id = d.id AND e.is_real) AS real_embeddings,
                   (SELECT count(*) FROM pages p WHERE p.document_id = d.id AND p.status = 'ocr_completed') AS ocr_pages,
                   (SELECT count(*) FROM pages p WHERE p.document_id = d.id AND length(p.text) < 20) AS empty_pages,
                   (SELECT coalesce(sum(length(p.text)), 0) FROM pages p WHERE p.document_id = d.id) AS chars
            FROM documents d ORDER BY d.id""").fetchall()
        jobs = {r["status"]: r["n"] for r in c.execute(
            "SELECT status, count(*) AS n FROM ingestion_jobs GROUP BY status")}
        failed = c.execute("SELECT document_id, error_code, left(last_error, 300) AS err FROM ingestion_jobs "
                           "WHERE status = 'failed'").fetchall()
    rows = [{**d, "files": by_sha.get(d["sha256"], [])} for d in docs]
    report = {"files": len(shas), "distinct_sha256": len(by_sha), "documents": len(docs), "jobs": jobs,
              "failed": failed, "documents_detail": rows,
              "totals": {k: sum(r[k] for r in rows) for k in
                         ("page_count", "chunk_count", "real_embeddings", "ocr_pages", "empty_pages", "chars")}}
    Path(args.results, "stats.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    for r in rows:
        print(f"{r['status']:10} p={r['page_count']:4} ch={r['chunk_count']:5} emb={r['real_embeddings']:5} "
              f"ocr={r['ocr_pages']:3} empty={r['empty_pages']:3} src={r['sources']} ocr_status={r['ocr_status']:10} "
              f"{', '.join(r['files'])}")
    print(json.dumps({k: report[k] for k in ("files", "distinct_sha256", "documents", "jobs", "totals")}, default=str))
    return 0


def load_qrels(pdf_dir: Path, path: Path = QRELS) -> list[dict]:
    shas = file_sha(pdf_dir)
    out = []
    for line in open(path, encoding="utf-8"):
        if not line.strip():
            continue
        q = json.loads(line)
        q["targets"] = {(shas[r["file"]], p) for r in q["relevant"] for p in r["pages"]}
        out.append(q)
    return out


def score(hits_pos: list[int | None], lat: list[float]) -> dict:
    k = len(hits_pos)
    return {"queries": k,
            "recall@1": round(sum(p is not None and p == 0 for p in hits_pos) / k, 4),
            "recall@5": round(sum(p is not None and p < 5 for p in hits_pos) / k, 4),
            "recall@10": round(sum(p is not None for p in hits_pos) / k, 4),
            "mrr@10": round(sum(1 / (p + 1) for p in hits_pos if p is not None) / k, 4),
            "latency_ms": {"p50": pct(lat, 0.5), "p95": pct(lat, 0.95), "max": round(max(lat), 2)}}


def first_hit(results, targets, sha_by_doc) -> int | None:
    for i, r in enumerate(results):
        if (sha_by_doc.get(r.document_id), r.page_number) in targets:
            return i
    return None


def cmd_evaluate(args) -> int:
    """Recall/MRR on answerable questions only (unanswerable ones are reported separately), plus
    page-level accuracy@1 (= Recall@1: the top result is a relevant page) and document-level
    accuracy@1 (the top result is from a relevant document, any page)."""
    from docintel.embeddings import create_embedder
    from docintel.rerank import create_reranker
    from docintel.search import SearchService

    s = settings_for(args)
    over = {k: v for k, v in (("search_fts_strategy", args.fts_strategy),
                              ("search_vector_weight", args.vector_weight),
                              ("search_rerank_model", args.rerank_model),
                              ("search_rerank_candidates", args.rerank_candidates)) if v is not None}
    s = s.model_copy(update=over)
    qrels = load_qrels(Path(args.pdf_dir), Path(args.qrels))
    answerable = [q for q in qrels if q["targets"]]
    unanswerable = [q for q in qrels if not q["targets"]]
    embedder = create_embedder(s.model_copy(update={"local_only": True}), threads=s.api_embedding_threads)
    reranker, load_s = None, None
    if args.rerank:
        t = time.perf_counter()
        reranker = create_reranker(s.model_copy(update={"local_only": True}),
                                   threads=args.rerank_threads or s.api_embedding_threads)
        reranker.score("warm up", ["warm up"])
        load_s = round(time.perf_counter() - t, 2)
    modes = ("hybrid",) if args.rerank else MODES
    result: dict = {"started": now(), "qrels": str(args.qrels), "queries": len(qrels),
                    "answerable": len(answerable), "unanswerable": len(unanswerable),
                    "search": {"fts_strategy": s.search_fts_strategy, "vector_weight": s.search_vector_weight,
                               "rerank": bool(args.rerank), "rerank_model": s.search_rerank_model if args.rerank else None,
                               "rerank_candidates": s.search_rerank_candidates if args.rerank else None,
                               "reranker_load_and_warmup_s": load_s,
                               "rerank_threads": (args.rerank_threads or s.api_embedding_threads) if args.rerank else None},
                    "modes": {}, "per_query": []}
    with connect(s) as conn:
        conn.execute("SET default_transaction_read_only = on")
        svc = SearchService(s, lambda: contextlib.nullcontext(conn), lambda: embedder,
                            (lambda: reranker) if reranker else None)
        sha_by_doc = {r["id"]: r["sha256"] for r in conn.execute("SELECT id, sha256 FROM documents")}
        svc.search("warm up the model and caches", top_k=10, rerank=bool(args.rerank))
        per_q = {q["id"]: {"id": q["id"], "query": q["query"], "category": q.get("category"),
                           "kind": q.get("kind", "keyword")} for q in qrels}
        for mode in modes:
            pos, lat, doc1 = [], [], []
            for q in answerable:
                for _ in range(args.repeats):
                    t = time.perf_counter()
                    resp = svc.search(q["query"], top_k=10, mode=mode, rerank=bool(args.rerank))
                    lat.append((time.perf_counter() - t) * 1000)
                p = first_hit(resp.results, q["targets"], sha_by_doc)
                pos.append(p)
                docs = {sha for sha, _ in q["targets"]}
                doc1.append(bool(resp.results) and sha_by_doc.get(resp.results[0].document_id) in docs)
                per_q[q["id"]][mode] = {"rank": None if p is None else p + 1,
                                        "top3": [(r.document_id, r.page_number) for r in resp.results[:3]]}
            m = score(pos, lat)
            m["page_accuracy@1"] = m["recall@1"]
            m["doc_accuracy@1"] = round(sum(doc1) / len(doc1), 4)
            for key in ("category", "kind"):
                groups: dict[str, list] = {}
                for q, p in zip(answerable, pos):
                    groups.setdefault(q.get(key) or "keyword", []).append(p)
                m[f"by_{key}"] = {c: {"queries": len(v), "recall@1": round(sum(x == 0 for x in v if x is not None) / len(v), 3),
                                      "recall@5": round(sum(x is not None and x < 5 for x in v) / len(v), 3),
                                      "mrr@10": round(sum(1 / (x + 1) for x in v if x is not None) / len(v), 3)}
                                  for c, v in sorted(groups.items())}
            un = []
            for q in unanswerable:
                resp = svc.search(q["query"], top_k=10, mode=mode, rerank=bool(args.rerank))
                top = resp.results[0] if resp.results else None
                un.append({"id": q["id"], "results": len(resp.results),
                           "top1_rrf": top and round(top.rrf_score, 4),
                           "top1_rerank": top and top.rerank_score,
                           "top1_vector_similarity": top and top.vector_similarity})
            m["unanswerable"] = un
            result["modes"][mode] = m
        result["per_query"] = list(per_q.values())
        result["doc_names"] = {r["id"]: r["original_filename"] for r in conn.execute(
            "SELECT id, original_filename FROM documents")}
        if args.rerank:  # answerable top-1 scores for comparison with the unanswerable ones
            result["answerable_top1_rerank"] = [
                svc.search(q["query"], top_k=1, rerank=True).results[0].rerank_score for q in answerable]
    result["finished"] = now()
    Path(args.results, args.out or "evaluation.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    for mname, v in result["modes"].items():
        print(mname, {k: v[k] for k in ("queries", "recall@1", "recall@5", "recall@10", "mrr@10",
                                        "doc_accuracy@1", "latency_ms")})
    if load_s is not None:
        print("reranker load+warm-up s:", load_s)
    return 0


def cmd_api(args) -> int:
    s = settings_for(args)
    qrels = load_qrels(Path(args.pdf_dir), Path(args.qrels))
    with connect(s) as conn:
        sha_by_doc = {r["id"]: r["sha256"] for r in conn.execute("SELECT id, sha256 FROM documents")}
    health = json.loads(urllib.request.urlopen(args.url + "/health", timeout=30).read())
    out: dict = {"started": now(), "url": args.url, "health": health, "modes": {}}

    class R:  # minimal adapter so first_hit() works on JSON results
        def __init__(self, d):
            self.document_id, self.page_number = d["document_id"], d["page_number"]

    urllib.request.urlopen(args.url + "/search?" + urllib.parse.urlencode({"q": "warm up"}), timeout=60).read()
    for mode in MODES:
        pos, lat, server = [], [], []
        for q in qrels:
            body = json.dumps({"query": q["query"], "top_k": 10, "mode": mode}).encode()
            req = urllib.request.Request(args.url + "/search", data=body, headers={"Content-Type": "application/json"})
            t = time.perf_counter()
            resp = json.loads(urllib.request.urlopen(req, timeout=60).read())
            lat.append((time.perf_counter() - t) * 1000)
            tm = resp.get("timings_ms") or {}
            if tm:  # server-side: total if reported, else the sum of its stages
                server.append(float(tm.get("total_ms", sum(tm.values()))))
            pos.append(first_hit([R(r) for r in resp["results"]], q["targets"], sha_by_doc))
        out["modes"][mode] = {**score(pos, lat),
                              "server_took_ms": {"p50": pct(server, 0.5), "p95": pct(server, 0.95)} if server else None}
        print(mode, {k: out["modes"][mode][k] for k in ("recall@1", "recall@5", "mrr@10", "latency_ms", "server_took_ms")})
    out["finished"] = now()
    Path(args.results, "api_evaluation.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["ingest", "stats", "evaluate", "api"])
    ap.add_argument("--pdf-dir", required=True)
    ap.add_argument("--db-name", required=True)
    ap.add_argument("--data-dir", default="data/realworld/data")
    ap.add_argument("--results", required=True)
    ap.add_argument("--profile", default="performance", choices=["performance", "light"])
    ap.add_argument("--repeats", type=int, default=3, help="timed repetitions per query (evaluate)")
    ap.add_argument("--url", default="http://127.0.0.1:8010")
    ap.add_argument("--qrels", default=str(QRELS), help="judged queries (default: benchmarks/realworld_qrels.jsonl)")
    ap.add_argument("--out", help="output file name for evaluate (default evaluation.json)")
    ap.add_argument("--fts-strategy", choices=["all_then_any", "all_then_coverage", "all_else_coverage"], help="override (evaluate)")
    ap.add_argument("--vector-weight", type=float, help="override RRF weight of the vector list (evaluate)")
    ap.add_argument("--rerank", action="store_true", help="hybrid + local cross-encoder reranking (evaluate)")
    ap.add_argument("--rerank-model", help="override DOCINTEL_SEARCH_RERANK_MODEL (evaluate)")
    ap.add_argument("--rerank-candidates", type=int, help="override DOCINTEL_SEARCH_RERANK_CANDIDATES (evaluate)")
    ap.add_argument("--rerank-threads", type=int, help="ONNX threads for the cross-encoder (default: API threads)")
    args = ap.parse_args()
    Path(args.results).mkdir(parents=True, exist_ok=True)
    return {"ingest": cmd_ingest, "stats": cmd_stats, "evaluate": cmd_evaluate, "api": cmd_api}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
