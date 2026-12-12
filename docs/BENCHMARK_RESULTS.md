# Benchmark results (B5/B6) — 10,000 PDFs, real pipeline

_Run: 2026-12-12. Every number below was measured (database queries, worker logs, 5-second
resource samples, test output) unless it is explicitly labelled **estimate** or **projection**.
Raw artefacts are git-ignored under `benchmarks/results/` (see "Reproduce")._

**Scope, stated plainly:** this is a **synthetic** corpus generated for the test (short, clean,
templated documents). It proves that the pipeline ingests, OCRs, embeds, indexes and searches
10,000 PDFs on this laptop without failures or data loss, and gives real throughput and latency
figures *for documents like these*. It is **not** a measurement of real-world document quality,
of long or messy PDFs, or of 100k+ scale. For real documents see
[REALWORLD_VALIDATION.md](REALWORLD_VALIDATION.md).

### Synthetic vs real (all measured, same laptop)

| | Synthetic 10k (this page) | Real-world 26 PDFs (B7–B9) |
|---|---|---|
| Documents / pages / chunks | 10,000 / 24,122 / 45,830 | 28 / 2,683 / 10,091 |
| Ingestion failures | 0 | 0 |
| Throughput on AC (2 × 8 threads) | 2.46 PDFs/s · 11.25 chunks/s | 0.031 PDFs/s (avg. 96 pages) · 11.28 chunks/s (batch 16) |
| Peak worker RAM | 778 MB | 1,670 MB (batch 16) · 5,095 MB (batch 64) |
| Judged questions | 300 generated needle queries | 157 hand-judged (147 answerable) |
| Hybrid Recall@1 / MRR@10 | 1.000 / 1.000 | 0.585 / 0.687 (0.653 / 0.739 with the opt-in reranker) |
| Hybrid p50 / p95 | 28.5 / 40.8 ms | 71 / 187 ms (reranker: 1.5–2.1 s / 2.1–3.0 s) |

**Hardware used (measured, not a minimum):** Intel Core Ultra 9 185H (22 logical CPUs), 31.4 GB RAM, NVMe SSD; WSL2 VM
for PostgreSQL capped at 6 GB. Ingestion used ≤ 1.7 GB for both workers at batch 16 plus ≤ 2.9 GB for PostgreSQL;
the search process ~250 MB (~1.3 GB with the reranker). Smaller machines are untested.

## Summary

| | Result |
|---|---|
| PDFs | **10,000 / 10,000 completed**, 0 failed, 0 unfinished (10,000 distinct SHA-256, 10,000 jobs, all `succeeded`) |
| Pages · chunks · embeddings | **24,122 · 45,830 · 45,830** (all real, `BAAI/bge-small-en-v1.5`, 384-d, 0 chunks without a vector) |
| OCR | **50 / 50** image-only documents, **125 / 125** scanned pages OCR'd (`completed`); 0 text documents sent to OCR |
| Processing time | **4,709 s (78.5 min)** in two segments (one interruption, see below); 4,927 s (82.1 min) including registration |
| Throughput on AC power | **2.46 docs/s · 5.92 pages/s · 11.25 chunks(=embeddings)/s** (7,988 documents over 3,247 s) |
| Throughput on battery | 1.38 docs/s · 6.36 chunks/s (2,012 documents over 1,462 s) — **1.8× slower** |
| Database growth | 8.6 MB → **342.7 MB** (+334.1 MB ≈ 33 KB per PDF, ≈ 7.3 KB per chunk incl. indexes) |
| Search quality (300 queries/case) | Hybrid **Recall@1 = Recall@10 = MRR@10 = 1.000**; full-text 1.000; vector-only **0.043 Recall@10** (explained below) |
| Search latency (in-process, warm) | full-text **p50 2.8 / p95 4.2 ms**; hybrid **p50 28.5 / p95 40.8 ms**; vector p50 24.8 / p95 39.2 ms |
| Integrity | page counts match the generator for all 10,000; 0 chunks crossing pages; source files SHA-256-verified (10,000/10,000) |
| Application database | Unchanged: 1 document / 15 pages / 52 chunks / 52 embeddings, identical checksums |

## Hardware and software

| | |
|---|---|
| Laptop | Intel Core Ultra 9 185H (16 cores / 22 logical, 2.3 GHz base), 31.4 GB RAM, WD PC SN740 1 TB NVMe, Windows 11 Home |
| Workers | Windows, Python 3.12.10, profile `performance` = **2 processes × 8 ONNX threads**; embedding batch 64 (the default at the time; 16 since B8 — on short synthetic documents the batch is never full, so this run is unaffected) |
| Embedding model | fastembed 0.9.1, `BAAI/bge-small-en-v1.5` (384-d, ONNX on CPU, loaded from `models/`, never downloaded at run time) |
| OCR | Tesseract 5.3.4 in WSL Ubuntu-24.04, 300 dpi |
| Database | PostgreSQL 17.12 + pgvector 0.8.7, standalone Docker Engine in WSL2 (VM capped at 6 GB / 8 CPUs by `.wslconfig`), `127.0.0.1:5435`, separate database `docintel_bench` |
| Power | Segment 1 on AC; segment 2 on battery until 14:11:45, then AC (Windows Kernel-Power event 105) |

## Dataset

`benchmarks/generate_pdfs.py --count 10000 --scanned 50 --seed 20261212` (deterministic; reportlab
invariant mode, so the same seed gives byte-identical PDFs and SHA-256s).

| | |
|---|---|
| Files | 10,000 PDFs in 100 sub-folders, 62.0 MB (61,994,227 bytes), generated in 250.8 s |
| Pages | 24,122 (1–4 per document, ~800–1,600 characters per page); 5 types: invoice, contract, report, memo, manual |
| Scanned | 50 image-only documents (125 pages, no text layer) to exercise OCR |
| Ground truth | `manifest.jsonl`: per file SHA-256, page count, and one unique "needle" sentence on a known page: *"The Quasar-05305 project reference is REF-T0YD8P3 and the responsible engineer is Pavel Grieve."* |

## Method

1. `benchmarks/run_benchmark.py` creates/migrates the isolated database (name must end in
   `_bench`; it refuses the application database), then runs the **normal CLI**:
   `python -m docintel ingest data/bench/pdfs --profile performance` with the real model, OCR on,
   originals copied (by SHA-256) to a separate data folder. Nothing is simulated.
2. While it runs, it samples Windows CPU/RAM, all `python*` processes and the WSL VM every 5 s,
   and `docker stats` every 30 s.
3. After ingestion: counts and sizes (`pg_database_size`, per relation), integrity against the
   manifest, and the search evaluation.
4. Interrupted runs are resumed with `--resume` into a new results folder;
   `benchmarks/reconcile.py` combines the segments from their logs.
5. `--evaluate-only` re-runs integrity + search on the finished database without ingesting.

## Ingestion — what happened

| Segment | Time (IST) | Power | Registration | Processing | Documents | Pages / chunks extracted | Vectors | OCR pages | docs/s | chunks/s |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 01:19:43 – 02:05:55 | AC | 10,000 new, 211.3 s | 2,557.3 s | 6,295 | 15,135 / 28,763 | 28,763 | 76 | 2.46 | 11.25 |
| — | 02:05:55 – 13:47:08 | | *paused 11.7 h (stopped by system memory pressure)* | | | | | | | |
| 2a | 13:47:23 – 14:11:45 | battery | 10,000 already known, 0 new, 8.9 s | 1,461.9 s | 2,012 | 4,902 / 9,300 | 9,300 | 26 | 1.38 | 6.36 |
| 2b | 14:11:45 – 14:23:29 | AC | | 690.0 s | 1,693 | 4,078 / 7,754 | 7,767 | 23 | 2.45 | 11.24 |
| **Total** | | | | **4,709.1 s** | **10,000** | **24,115 / 45,817** (+7 / +13, see below) | **45,830** | **125** | 2.12 | 9.73 |

* **The interruption.** During segment 1, Windows available RAM fell from 12.9 GB to **244 MB**
  while the benchmark's own Python processes stayed at **≤ 778 MB** private memory and the
  WSL VM at ≤ 1.4 GB — the pressure came from outside the pipeline. The run was stopped with 2
  jobs mid-flight. Nothing was corrupted: each document's extraction and each embedding batch
  commit separately.
* **Recovery worked as designed.** On resume, registration skipped all 10,000 known files
  (path + size + mtime, no re-hashing) and created 0 jobs; the 2 interrupted jobs' leases had
  expired and were requeued (`lease_expired`, logged as `recovered expired job`). Their second
  attempt **skipped extraction** (already committed: 7 pages, 13 chunks) and computed only the
  13 missing vectors. Final job attempts: 9,998 × 1, 2 × 2. No document was processed twice,
  0 jobs failed, 0 retries.
* **AC vs battery** (same code, same document mix: ~2.5 pages / 4.7 chunks per document):
  mean embedding time per job 0.55–0.57 s on AC vs **1.21 s on battery**; system CPU averaged
  78.5–87 % on AC vs 49.7 % on battery (the battery power plan throttles the CPU).
  Throughput on battery was 0.56× AC.
* **Projection (not measured):** an uninterrupted all-AC run at 2.46 docs/s would take ≈ 4,065 s
  (≈ 68 min) of processing for this corpus.
* Embedding dominates the cost: extraction is ~0.01–0.06 s per document; OCR ≈ 0.6 s per page.

### Resources while workers ran (5-second samples)

| | Segment 1 (AC, 220 samples) | Segment 2a battery (146) | Segment 2b AC (60) |
|---|---|---|---|
| System CPU (22 logical CPUs) | avg 87.2 % · p95 90 % | avg 49.7 % · p95 73 % | avg 78.5 % · p95 88 % |
| Benchmark Python CPU (% of machine) | avg 54.1 % · max 68.9 % | avg 38.2 % | avg 61.3 % · max 71.0 % |
| Benchmark Python private memory (all 6 processes) | avg 701 MB · max **778 MB** | avg 717 MB · max 741 MB | avg 725 MB · max 751 MB |
| WSL VM (PostgreSQL) private memory | avg 1,078 MB · max 1,433 MB | avg 2,253 MB · max 2,385 MB | avg 2,131 MB · max 2,882 MB |
| Windows available RAM | min **244 MB** (external pressure) | min 14,966 MB | min 14,767 MB |

## Database after 10,000 PDFs

| | |
|---|---|
| Size | 8,591,027 → **342,709,939 bytes** (8.6 → 342.7 MB) |
| documents / document_sources / ingestion_jobs | 10,000 / 10,000 / 10,000 |
| pages / chunks / embeddings | 24,122 / 45,830 / 45,830 |
| Stored originals (`data/bench/data`) | 61,994,227 bytes — exactly the corpus size |

| Largest relations | total | main |
|---|---|---|
| embeddings (table, with TOAST) | 163.4 MB | 71.6 MB |
| chunks (table) | 98.8 MB | 74.1 MB |
| `embeddings_hnsw_cosine_idx` (HNSW, m=16, ef_construction=64) | 89.5 MB | 89.5 MB |
| pages (table) | 36.5 MB | 34.2 MB |
| `chunks_tsv_idx` (GIN) | 15.2 MB | 15.1 MB |
| documents | 9.9 MB | 7.9 MB |

## Search evaluation

300 manifest entries sampled with seed 7 (the same sample for every case and every run); `top_k = 10`;
in-process `SearchService` (no HTTP), warm model; AC power. A query **counts as a hit only if a
result is the right document *and* the right page** (the needle's page). MRR@10 = mean of 1/rank of
the first correct page (0 if not in the top 10). Source: `benchmarks/results/bench_10k_final/evaluation.json`
(`--evaluate-only`, 14:24:16–14:24:54 IST).

| Case | Mode | Example query | R@1 | R@5 | R@10 | MRR@10 | doc R@10 | p50 ms | p95 ms | max ms |
|---|---|---|---|---|---|---|---|---|---|---|
| `fts_exact_ref` | full-text | `REF-T0YD8P3` | **1.000** | 1.000 | 1.000 | **1.000** | 1.000 | **2.76** | **4.18** | 7.62 |
| `hybrid_question` | hybrid | *Who is the responsible engineer for the Quasar-05305 project?* | **1.000** | 1.000 | 1.000 | **1.000** | 1.000 | **28.53** | **40.79** | 52.75 |
| `hybrid_ref_and_words` | hybrid | `project reference REF-T0YD8P3` | **1.000** | 1.000 | 1.000 | **1.000** | 1.000 | 26.27 | 35.46 | 45.78 |
| `vector_question` | vector | (same question) | 0.003 | 0.027 | **0.043** | 0.012 | 0.043 | 24.79 | 39.24 | 48.41 |
| `vector_needle_sentence` (diagnostic) | vector | the full needle sentence | 0.010 | 0.020 | 0.037 | 0.016 | 0.037 | 31.42 | 49.04 | 60.82 |

* The runner's own evaluation right after ingestion (`bench_10k_resume/results.json`) gave **identical
  recall** for the four original cases and latencies within ±3 ms (p50 3.16 / 30.44 / 24.46 / 25.87 ms).
* Both plans use their index under default planner settings: vector → `embeddings_hnsw_cosine_idx`,
  full-text → `chunks_tsv_idx` (`EXPLAIN` recorded in `evaluation.json`).
* Latency is the server-side search call (query embedding ≈ 14 ms + SQL + fusion); HTTP adds
  ~2–4 ms (B3 measurement). Single client, sequential queries — **concurrency was not tested.**

### Why vector-only recall is low here (and why that is not a bug)

`benchmarks/vector_diagnostic.py` (read-only, 50 of the same queries, output in
`bench_10k_final/vector_diagnostic.txt`):

| Check | Result |
|---|---|
| Recall@10 with the HNSW index | 0.060 |
| Recall@10 with an **exact** sequential scan (index disabled) | **0.060** — identical |
| Overlap of HNSW and exact top-10 lists | **96.4 %** (the index is accurate) |
| A chunk's own text retrieves that chunk at rank 1 | **30 / 30** |
| Cosine distance query → true chunk vs → 10th exact neighbour | ~0.38 vs ~0.27 |

The 10,000 needle sentences share one template; they differ only in invented identifiers
(`Quasar-05305`, `REF-T0YD8P3`, made-up names), which a sentence-embedding model treats as
near-noise, and the needle is ~10 % of a 1,000-character chunk. Thousands of chunks are therefore
semantically closer to the query than the right one — even for exact search. The corpus is close to a
worst case for dense retrieval and a best case for keyword retrieval. **Hybrid (RRF) gets 100 %
because full-text matches the identifiers exactly** — which is the reason the system fuses both.
Vector search's value (paraphrases, no shared keywords) is *not* measured by this corpus; it was
checked on real text in B3 (arXiv paper: "label smoothing", "attention heads" → right pages) and by
the real-model regression test.

### Pilot (300 PDFs, before the 10k run) — and the RRF tie-break fix

Same generator, first 300 files, separate database `docintel_pilot_bench` (2026-12-12 01:15 IST, AC):
2.54 docs/s · 11.89 chunks/s; 2/2 scanned documents OCR'd; 0 chunks crossing pages.

| Case (300 queries) | R@1 before fix | R@1 after fix | R@10 | p50 / p95 ms (after) |
|---|---|---|---|---|
| fts_exact_ref | 1.00 | 1.00 | 1.00 | 1.42 / 2.08 |
| hybrid_question | **0.59** | **1.00** | 1.00 | 26.46 / 41.06 |
| hybrid_ref_and_words | **0.49** | **1.00** | 1.00 | 27.95 / 36.20 |
| vector_question | 0.06 | 0.06 | 0.34 | 20.64 / 29.29 |

The pilot exposed a fusion bug: when the right chunk was found only by full-text and a wrong one only
by vector at the same rank, their RRF scores tied exactly and the tie was broken by chunk id. The
tie-break now prefers the full-text match (then better best-rank, then chunk id); re-evaluating the
same database (no re-ingestion) moved hybrid Recall@1 from 0.59/0.49 to 1.00. Vector-only Recall@10
fell from 0.34 at 300 documents to 0.043 at 10,000 — consistent with the explanation above (more
look-alike template chunks competing for the top 10).

## Test results (same day, after the benchmark)

| Suite | Result |
|---|---|
| `python -m compileall src tests benchmarks` / `pip check` | OK / no broken requirements |
| Default suite `python -m pytest` | **275 passed, 0 failed, 0 skipped** (176 offline + 99 database/OCR/model) |
| … PostgreSQL integration (`-m integration`, isolated `docintel_test`) | 94 passed (incl. API end-to-end and the new real-PDF regression) |
| … OCR with real Tesseract (`-m ocr`) | 3 passed |
| … real embedding model (`-m model`) | 6 passed |
| Benchmark consistency (`-m benchmark`, read-only on `docintel_bench`) | **6 passed** (not in the default run) |

## Limitations and what is not proven

* **Synthetic documents.** Short (1–4 pages), clean, single-column, English, generated by reportlab.
  Real PDFs (long reports, tables, multi-column layouts, forms, bad scans) will be slower per
  document and produce more chunks; extraction quality on them is only spot-checked (one arXiv paper).
* **OCR at scale is light:** 125 clean rendered pages. Throughput and accuracy on real scans
  (skew, noise, handwriting) are not measured.
* **Retrieval metrics reflect the needle design**, not general relevance: exact identifiers favour
  full-text; vector-only recall here says nothing about semantic queries. No human-judged relevance set.
* **Search latency:** single sequential client, warm cache, 45,830 vectors. No concurrent-load test.
* **One machine, one run.** No repeated runs or variance; the run had an interruption and mixed power.
* **Throughput is bound by CPU embedding** (~11 chunks/s on AC).
* **100,000+ PDFs is not tested.** What the 10k numbers suggest (projections, not measurements):
  ~10× the chunks (≈ 460k) would need ≈ 11.3 h of embedding at 11.25 chunks/s on AC for documents like
  these, ≈ 3.3 GB of database, and an HNSW index of ≈ 0.9 GB that should still fit in memory. Unknowns:
  HNSW build/insert cost as the graph grows, `maintenance_work_mem` and WSL's 6 GB cap, vacuum/
  autovacuum behaviour, latency at that size, and disk usage of stored originals for real (larger) PDFs.

### Next steps toward 100k

1. Run a 100k synthetic corpus (or 20–50k real PDFs) on AC with nothing else heavy running; record
   HNSW insert cost over time and search latency at 100k.
2. Speed up embedding, the bottleneck: a faster/smaller model or quantised ONNX, an iGPU/NPU runtime
   (OpenVINO), or more worker machines pulling from the same queue (the design already supports this).
3. Load-test the API with concurrent clients; tune `hnsw.ef_search` and the connection pool.
4. Build a real-document relevance set (queries + judged pages) to measure retrieval quality honestly.
5. Raise the WSL memory cap or move PostgreSQL to dedicated storage before scaling further.

## Reproduce

```powershell
# from the project root, database running (docs/RUNBOOK_INTEGRATION.md), on AC power
python benchmarks/generate_pdfs.py --out data/bench/pdfs --count 10000 --scanned 50 --seed 20261212
python benchmarks/run_benchmark.py --pdf-dir data/bench/pdfs --db-name docintel_bench `
    --data-dir data/bench/data --results benchmarks/results/bench_10k --search-queries 300 --seed 7
# if interrupted: same command + --resume, with a NEW --results folder (the log file is overwritten)
python benchmarks/reconcile.py --segment benchmarks/results/bench_10k --segment benchmarks/results/bench_10k_resume `
    --ac-switch <time of the AC switch, if any> --out benchmarks/results/bench_10k_final/combined.json
python benchmarks/run_benchmark.py --pdf-dir data/bench/pdfs --db-name docintel_bench `
    --data-dir data/bench/data --results benchmarks/results/bench_10k_final --search-queries 300 --seed 7 --evaluate-only
python benchmarks/vector_diagnostic.py
python benchmarks/report.py benchmarks/results/bench_10k_resume    # Markdown tables from results.json
python -m pytest -m benchmark -rs                                   # consistency checks (read-only)
```

Keep WSL running for the whole benchmark (e.g. `wsl -d Ubuntu-24.04 -u root -- sleep infinity` in a
separate window): an idle WSL VM shuts down and takes PostgreSQL with it — this happened once before the
resume (connection refused at start-up, no data affected).
